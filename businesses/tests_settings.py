import io
import shutil
import tempfile
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.exceptions import ValidationError
from django.db import connection, IntegrityError
from django.db.migrations.executor import MigrationExecutor
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import resolve, reverse

from .forms import BusinessSettingsForm
from .models import Business, BusinessMembership
from .utils import DEFAULT_BUSINESS_TIME_ZONE, validate_iana_time_zone


def make_png_bytes():
    from PIL import Image

    buffer = io.BytesIO()
    Image.new("RGB", (12, 12), color=(20, 120, 100)).save(buffer, format="PNG")
    return buffer.getvalue()


class BusinessSettingsTests(TestCase):
    def setUp(self):
        self.user_model = get_user_model()
        self.owner = self.user_model.objects.create_user(
            username="settings_owner", email="owner@example.com", password="StrongPass!2345"
        )
        self.manager = self.user_model.objects.create_user(
            username="settings_manager", password="StrongPass!2345"
        )
        self.staff = self.user_model.objects.create_user(
            username="settings_staff", password="StrongPass!2345"
        )
        self.outsider = self.user_model.objects.create_user(
            username="settings_outsider", password="StrongPass!2345"
        )
        self.inactive = self.user_model.objects.create_user(
            username="settings_inactive", password="StrongPass!2345"
        )

        self.business = Business.objects.create(
            name="Sunrise Clinic",
            business_type="Clinic",
            phone="1111111111",
            email="old@example.com",
            address="1 Old Street",
            description="Old description",
        )
        self.other_business = Business.objects.create(
            name="Other Business",
            business_type="Salon",
            phone="2222222222",
        )
        BusinessMembership.objects.create(user=self.owner, business=self.business, role="OWNER", is_active=True)
        BusinessMembership.objects.create(user=self.manager, business=self.business, role="MANAGER", is_active=True)
        BusinessMembership.objects.create(user=self.staff, business=self.business, role="STAFF", is_active=True)
        BusinessMembership.objects.create(user=self.inactive, business=self.business, role="OWNER", is_active=False)
        BusinessMembership.objects.create(user=self.outsider, business=self.other_business, role="OWNER", is_active=True)
        # Owner is only STAFF in other business -> no settings permission there.
        BusinessMembership.objects.create(user=self.owner, business=self.other_business, role="STAFF", is_active=True)

    def url(self, business=None, **kwargs):
        kwargs.setdefault("slug", (business or self.business).slug)
        return reverse("businesses:business_settings", kwargs=kwargs)

    def valid_payload(self, **overrides):
        payload = {
            "name": "Sunrise Dental",
            "business_type": "Dental clinic",
            "phone": "+1 (555) 222-3333",
            "email": "new@example.com",
            "address": "2 New Street",
            "description": "Updated description",
            "time_zone": "Europe/London",
        }
        payload.update(overrides)
        return payload

    def test_route_resolves(self):
        self.assertEqual(resolve("/businesses/sunrise-clinic/settings/").view_name, "businesses:business_settings")
        self.assertEqual(self.url(), "/businesses/sunrise-clinic/settings/")

    def test_owner_can_access_and_update_settings(self):
        self.client.force_login(self.owner)
        resp = self.client.get(self.url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "Business settings")
        self.assertContains(resp, DEFAULT_BUSINESS_TIME_ZONE)
        self.assertContains(resp, 'name="time_zone"')
        self.assertContains(resp, "csrfmiddlewaretoken")

        resp = self.client.post(self.url(), self.valid_payload())
        self.assertRedirects(resp, self.url())
        self.business.refresh_from_db()
        self.assertEqual(self.business.name, "Sunrise Dental")
        self.assertEqual(self.business.business_type, "Dental clinic")
        self.assertEqual(self.business.phone, "+15552223333")
        self.assertEqual(self.business.email, "new@example.com")
        self.assertEqual(self.business.address, "2 New Street")
        self.assertEqual(self.business.description, "Updated description")
        self.assertEqual(self.business.time_zone, "Europe/London")
        self.assertEqual(self.business.slug, "sunrise-clinic")

    def test_settings_link_on_detail_only_visible_to_owner(self):
        self.client.force_login(self.owner)
        self.assertContains(self.client.get(reverse("businesses:detail", kwargs={"slug": self.business.slug})), self.url())
        self.client.force_login(self.manager)
        self.assertNotContains(self.client.get(reverse("businesses:detail", kwargs={"slug": self.business.slug})), self.url())

    def test_manager_and_staff_get_403(self):
        for user in (self.manager, self.staff):
            self.client.force_login(user)
            self.assertEqual(self.client.get(self.url()).status_code, 403)
            self.assertEqual(self.client.post(self.url(), self.valid_payload(name="Hacked")).status_code, 403)
        self.business.refresh_from_db()
        self.assertEqual(self.business.name, "Sunrise Clinic")

    def test_non_member_and_inactive_member_get_404(self):
        stranger = self.user_model.objects.create_user(username="stranger", password="StrongPass!2345")
        self.client.force_login(stranger)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.assertEqual(self.client.post(self.url(), self.valid_payload()).status_code, 404)

        self.client.force_login(self.inactive)
        self.assertEqual(self.client.get(self.url()).status_code, 404)
        self.assertEqual(self.client.post(self.url(), self.valid_payload()).status_code, 404)

    def test_anonymous_redirected_to_login(self):
        url = self.url()
        resp = self.client.get(url)
        self.assertRedirects(resp, f"/accounts/login/?next={url}")

    def test_invalid_form_data_rejected(self):
        self.client.force_login(self.owner)
        resp = self.client.post(
            self.url(),
            self.valid_payload(name="", phone="not-a-phone", time_zone="Mars/Olympus"),
        )
        self.assertEqual(resp.status_code, 200)
        form = resp.context["form"]
        self.assertIn("name", form.errors)
        self.assertIn("phone", form.errors)
        self.assertIn("time_zone", form.errors)
        self.business.refresh_from_db()
        self.assertEqual(self.business.name, "Sunrise Clinic")
        self.assertEqual(self.business.phone, "1111111111")
        self.assertEqual(self.business.time_zone, DEFAULT_BUSINESS_TIME_ZONE)

    def test_slug_cannot_be_changed_via_post(self):
        self.client.force_login(self.owner)
        self.client.post(self.url(), self.valid_payload(name="Renamed Clinic", slug="hijacked-slug"))
        self.business.refresh_from_db()
        self.assertEqual(self.business.slug, "sunrise-clinic")
        self.assertEqual(self.business.name, "Renamed Clinic")
        self.assertFalse(Business.objects.filter(slug="hijacked-slug").exists())

    def test_membership_and_ownership_cannot_be_changed_via_post(self):
        self.client.force_login(self.owner)
        payload = self.valid_payload()
        payload.update({
            "user": str(self.outsider.pk),
            "owner": str(self.outsider.pk),
            "role": "MANAGER",
            "is_active": "off",
        })
        resp = self.client.post(self.url(), payload)
        self.assertRedirects(resp, self.url())
        self.assertEqual(
            BusinessMembership.objects.get(user=self.owner, business=self.business).role,
            "OWNER",
        )
        self.assertTrue(BusinessMembership.objects.get(user=self.owner, business=self.business).is_active)
        self.assertFalse(
            BusinessMembership.objects.filter(user=self.outsider, business=self.business).exists()
        )

    def test_business_a_settings_cannot_be_modified_through_business_b_url(self):
        self.client.force_login(self.owner)  # OWNER in A, STAFF in B
        resp = self.client.post(self.url(business=self.other_business), self.valid_payload(name="Hijack"))
        self.assertEqual(resp.status_code, 403)
        self.business.refresh_from_db()
        self.other_business.refresh_from_db()
        self.assertEqual(self.business.name, "Sunrise Clinic")
        self.assertEqual(self.other_business.name, "Other Business")

        # No membership in other business at all -> 404.
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url(business=self.other_business)).status_code, 404)

    def test_valid_iana_timezones_accepted(self):
        self.client.force_login(self.owner)
        for tz in ("Asia/Kolkata", "Europe/London", "America/New_York", "Australia/Sydney", "UTC"):
            with self.subTest(time_zone=tz):
                resp = self.client.post(self.url(), self.valid_payload(time_zone=tz))
                self.assertRedirects(resp, self.url())
                self.business.refresh_from_db()
                self.assertEqual(self.business.time_zone, tz)

    def test_invalid_timezones_rejected(self):
        for tz in ("Mars/Olympus", "Not/A_Zone", "../etc/passwd", "/Europe/London", ""):
            with self.subTest(time_zone=tz):
                with self.assertRaises(ValidationError):
                    validate_iana_time_zone(tz)
        self.client.force_login(self.owner)
        resp = self.client.post(self.url(), self.valid_payload(time_zone="Invalid/Zone"))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("time_zone", resp.context["form"].errors)
        self.business.refresh_from_db()
        self.assertEqual(self.business.time_zone, DEFAULT_BUSINESS_TIME_ZONE)

    def test_form_excludes_sensitive_fields(self):
        self.assertNotIn("slug", BusinessSettingsForm.Meta.fields)
        self.assertNotIn("is_active", BusinessSettingsForm.Meta.fields)
        self.assertNotIn("created_at", BusinessSettingsForm.Meta.fields)
        for field in ("name", "phone", "email", "address", "description", "logo", "time_zone"):
            self.assertIn(field, BusinessSettingsForm.Meta.fields)

    def test_integrity_error_does_not_leak_details(self):
        # Regression: existing IntegrityError path in settings view does not leak DB details.
        self.client.force_login(self.owner)
        with patch.object(Business, "save", side_effect=IntegrityError("secret db detail")):
            resp = self.client.post(self.url(), self.valid_payload())
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "secret db detail")
        self.assertContains(resp, "could not be saved")


TEMP_MEDIA_ROOT = tempfile.mkdtemp(prefix="qflow-test-logos-")


@override_settings(MEDIA_ROOT=TEMP_MEDIA_ROOT)
class BusinessLogoSettingsTests(TestCase):
    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(TEMP_MEDIA_ROOT, ignore_errors=True)
        super().tearDownClass()

    def setUp(self):
        self.user_model = get_user_model()
        self.owner = self.user_model.objects.create_user(username="logo_owner", password="StrongPass!2345")
        self.business = Business.objects.create(name="Logo Biz", business_type="Clinic", phone="1234567890")
        BusinessMembership.objects.create(user=self.owner, business=self.business, role="OWNER", is_active=True)
        self.client.force_login(self.owner)
        self.url = reverse("businesses:business_settings", kwargs={"slug": self.business.slug})

    def payload(self, **overrides):
        data = {
            "name": "Logo Biz",
            "business_type": "Clinic",
            "phone": "1234567890",
            "email": "",
            "address": "",
            "description": "",
            "time_zone": DEFAULT_BUSINESS_TIME_ZONE,
        }
        data.update(overrides)
        return data

    def test_valid_png_logo_is_uploaded(self):
        png = SimpleUploadedFile("logo.png", make_png_bytes(), content_type="image/png")
        resp = self.client.post(self.url, self.payload(logo=png))
        self.assertRedirects(resp, self.url)
        self.business.refresh_from_db()
        self.assertTrue(self.business.logo.name.startswith("business_logos/"))
        self.assertTrue(self.business.logo.name.endswith(".png"))
        self.business.logo.close()

    def test_existing_logo_preserved_when_no_new_file_submitted(self):
        png = SimpleUploadedFile("first.png", make_png_bytes(), content_type="image/png")
        self.business.logo = png
        self.business.save()
        original_name = self.business.logo.name

        resp = self.client.post(self.url, self.payload(name="Logo Biz Updated"))
        self.assertRedirects(resp, self.url)
        self.business.refresh_from_db()
        self.assertEqual(self.business.logo.name, original_name)
        self.assertEqual(self.business.name, "Logo Biz Updated")
        self.business.logo.close()

    def test_fake_image_with_spoofed_content_type_rejected(self):
        fake = SimpleUploadedFile("fake.png", b"<script>alert(1)</script>", content_type="image/png")
        resp = self.client.post(self.url, self.payload(logo=fake))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("logo", resp.context["form"].errors)
        self.business.refresh_from_db()
        self.assertFalse(self.business.logo)

    def test_disallowed_image_format_rejected(self):
        from PIL import Image

        buffer = io.BytesIO()
        Image.new("RGB", (4, 4)).save(buffer, format="BMP")
        bmp = SimpleUploadedFile("logo.bmp", buffer.getvalue(), content_type="image/bmp")
        resp = self.client.post(self.url, self.payload(logo=bmp))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("logo", resp.context["form"].errors)
        self.business.refresh_from_db()
        self.assertFalse(self.business.logo)

    def test_oversized_logo_rejected(self):
        big = SimpleUploadedFile("huge.png", b"x" * (2 * 1024 * 1024 + 1), content_type="image/png")
        resp = self.client.post(self.url, self.payload(logo=big))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("logo", resp.context["form"].errors)
        self.business.refresh_from_db()
        self.assertFalse(self.business.logo)


class BusinessTimeZoneMigrationTests(TransactionTestCase):
    def test_existing_businesses_receive_default_timezone(self):
        migrate_to = [("businesses", "0003_service_token_prefix_alter_business_phone_and_more")]
        migrate_from = [("businesses", "0004_business_time_zone")]
        executor = MigrationExecutor(connection)
        executor.migrate(migrate_to)
        try:
            old_apps = executor.loader.project_state(migrate_to).apps
            OldBusiness = old_apps.get_model("businesses", "Business")
            legacy = OldBusiness.objects.create(
                name="Legacy Clinic",
                slug="legacy-clinic",
                business_type="Clinic",
                phone="1234567890",
            )

            executor = MigrationExecutor(connection)
            executor.migrate(migrate_from)
            self.assertEqual(Business.objects.get(pk=legacy.pk).time_zone, DEFAULT_BUSINESS_TIME_ZONE)
        finally:
            MigrationExecutor(connection).migrate(migrate_from)
