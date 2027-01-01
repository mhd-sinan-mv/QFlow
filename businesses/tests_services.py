from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Business, BusinessMembership, Service


class ServiceManagementTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="owner", password="StrongPass!2345")
        self.manager = get_user_model().objects.create_user(username="manager", password="StrongPass!2345")
        self.staff = get_user_model().objects.create_user(username="staff", password="StrongPass!2345")
        self.outsider = get_user_model().objects.create_user(username="outsider", password="StrongPass!2345")

        self.business = Business.objects.create(name="Clinic A", business_type="Clinic", phone="1111111111")
        self.other_business = Business.objects.create(name="Clinic B", business_type="Clinic", phone="2222222222")

        BusinessMembership.objects.create(user=self.owner, business=self.business, role="OWNER", is_active=True)
        BusinessMembership.objects.create(user=self.manager, business=self.business, role="MANAGER", is_active=True)
        BusinessMembership.objects.create(user=self.staff, business=self.business, role="STAFF", is_active=True)
        # outsider has membership in other business only
        BusinessMembership.objects.create(user=self.outsider, business=self.other_business, role="OWNER", is_active=True)

        self.service = Service.objects.create(
            business=self.business,
            name="Consultation",
            description="General consult",
            estimated_duration=15,
            token_prefix="CON",
            is_active=True,
        )
        self.other_service = Service.objects.create(
            business=self.other_business,
            name="Other Biz Service",
            estimated_duration=10,
            token_prefix="OTH",
            is_active=True,
        )

    def url(self, name, **kwargs):
        kwargs.setdefault("slug", self.business.slug)
        return reverse(name, kwargs=kwargs)

    def valid_payload(self, **overrides):
        data = {
            "name": "Dental Cleaning",
            "description": "Teeth cleaning",
            "estimated_duration": 30,
            "token_prefix": "DENT",
            "is_active": "on",
        }
        data.update(overrides)
        return data

    # --- list ---
    def test_active_members_can_view_service_list(self):
        for user in (self.owner, self.manager, self.staff):
            self.client.force_login(user)
            resp = self.client.get(self.url("businesses:service_list"))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, "Consultation")
            self.assertNotContains(resp, "Other Biz Service")

    def test_non_member_cannot_view_service_list(self):
        self.client.force_login(self.outsider)
        resp = self.client.get(self.url("businesses:service_list"))
        self.assertEqual(resp.status_code, 404)

    def test_inactive_membership_denied_service_list(self):
        inactive = get_user_model().objects.create_user(username="inactive", password="StrongPass!2345")
        BusinessMembership.objects.create(user=inactive, business=self.business, role="STAFF", is_active=False)
        self.client.force_login(inactive)
        resp = self.client.get(self.url("businesses:service_list"))
        self.assertEqual(resp.status_code, 404)

    def test_anonymous_redirected_from_service_list(self):
        resp = self.client.get(self.url("businesses:service_list"))
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/accounts/login/?next=", resp.url)

    # --- create ---
    def test_owner_can_create_service(self):
        self.client.force_login(self.owner)
        resp = self.client.post(self.url("businesses:service_create"), self.valid_payload())
        self.assertRedirects(resp, self.url("businesses:service_list"))
        svc = Service.objects.get(business=self.business, name="Dental Cleaning")
        self.assertEqual(svc.estimated_duration, 30)
        self.assertEqual(svc.token_prefix, "DENT")
        self.assertTrue(svc.is_active)

    def test_manager_can_create_service(self):
        self.client.force_login(self.manager)
        resp = self.client.post(self.url("businesses:service_create"), self.valid_payload(name="X-Ray", token_prefix="XRAY"))
        self.assertRedirects(resp, self.url("businesses:service_list"))
        self.assertTrue(Service.objects.filter(business=self.business, name="X-Ray").exists())

    def test_staff_cannot_create_service(self):
        self.client.force_login(self.staff)
        resp = self.client.get(self.url("businesses:service_create"))
        self.assertEqual(resp.status_code, 403)
        resp = self.client.post(self.url("businesses:service_create"), self.valid_payload(name="Nope", token_prefix="NOP"))
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(Service.objects.filter(business=self.business, name="Nope").exists())

    def test_service_assigned_to_authorized_business_not_post_data(self):
        self.client.force_login(self.owner)
        payload = self.valid_payload(name="Scoped", token_prefix="SCP")
        payload["business"] = self.other_business.pk
        self.client.post(self.url("businesses:service_create"), payload)
        svc = Service.objects.get(name="Scoped")
        self.assertEqual(svc.business, self.business)
        self.assertNotEqual(svc.business, self.other_business)

    def test_invalid_service_data_rejected(self):
        self.client.force_login(self.owner)
        payload = self.valid_payload(name="", estimated_duration=0, token_prefix="bad prefix!")
        resp = self.client.post(self.url("businesses:service_create"), payload)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Service.objects.filter(business=self.business).count(), 1)  # only existing

    def test_duplicate_token_prefix_rejected_per_business(self):
        self.client.force_login(self.owner)
        payload = self.valid_payload(name="Another", token_prefix="CON")  # conflicts with existing
        resp = self.client.post(self.url("businesses:service_create"), payload)
        self.assertEqual(resp.status_code, 200)
        self.assertFalse(Service.objects.filter(business=self.business, name="Another").exists())

    def test_duplicate_name_rejected_within_business_case_insensitive(self):
        self.client.force_login(self.owner)
        payload = self.valid_payload(name="consultation", token_prefix="CON2")
        resp = self.client.post(self.url("businesses:service_create"), payload)
        self.assertEqual(resp.status_code, 200)
        self.assertEqual(Service.objects.filter(business=self.business).count(), 1)

    def test_same_name_allowed_in_different_business(self):
        # other business already has "Other Biz Service"; creating same name in this business is fine
        self.client.force_login(self.owner)
        payload = self.valid_payload(name="Other Biz Service", token_prefix="OBS")
        resp = self.client.post(self.url("businesses:service_create"), payload)
        self.assertRedirects(resp, self.url("businesses:service_list"))
        self.assertEqual(Service.objects.filter(name="Other Biz Service").count(), 2)

    # --- edit ---
    def test_owner_can_edit_service(self):
        self.client.force_login(self.owner)
        payload = self.valid_payload(name="Consultation Updated", token_prefix="CONU", description="Updated")
        resp = self.client.post(self.url("businesses:service_edit", service_id=self.service.pk), payload)
        self.assertRedirects(resp, self.url("businesses:service_list"))
        self.service.refresh_from_db()
        self.assertEqual(self.service.name, "Consultation Updated")
        self.assertEqual(self.service.token_prefix, "CONU")
        self.assertEqual(self.service.description, "Updated")

    def test_manager_can_edit_service(self):
        self.client.force_login(self.manager)
        resp = self.client.post(self.url("businesses:service_edit", service_id=self.service.pk), self.valid_payload(name="Mgr Edit", token_prefix="MGR"))
        self.assertRedirects(resp, self.url("businesses:service_list"))
        self.service.refresh_from_db()
        self.assertEqual(self.service.name, "Mgr Edit")

    def test_staff_cannot_edit_service(self):
        self.client.force_login(self.staff)
        resp = self.client.get(self.url("businesses:service_edit", service_id=self.service.pk))
        self.assertEqual(resp.status_code, 403)
        resp = self.client.post(self.url("businesses:service_edit", service_id=self.service.pk), self.valid_payload(name="Hacked"))
        self.assertEqual(resp.status_code, 403)
        self.service.refresh_from_db()
        self.assertEqual(self.service.name, "Consultation")

    def test_cannot_edit_other_business_service_by_id(self):
        self.client.force_login(self.owner)  # owner of business A
        # try to edit other_business's service using business A slug
        resp = self.client.get(self.url("businesses:service_edit", service_id=self.other_service.pk))
        self.assertEqual(resp.status_code, 404)
        resp = self.client.post(self.url("businesses:service_edit", service_id=self.other_service.pk), self.valid_payload(name="Stolen", token_prefix="STL"))
        self.assertEqual(resp.status_code, 404)
        self.other_service.refresh_from_db()
        self.assertEqual(self.other_service.name, "Other Biz Service")
        self.assertEqual(self.other_service.business, self.other_business)

    def test_invalid_edit_does_not_corrupt_data(self):
        self.client.force_login(self.owner)
        resp = self.client.post(self.url("businesses:service_edit", service_id=self.service.pk), self.valid_payload(name="", estimated_duration=-1))
        self.assertEqual(resp.status_code, 200)
        self.service.refresh_from_db()
        self.assertEqual(self.service.name, "Consultation")
        self.assertEqual(self.service.estimated_duration, 15)

    # --- toggle status ---
    def test_owner_can_deactivate_and_reactivate_service(self):
        self.client.force_login(self.owner)
        resp = self.client.post(self.url("businesses:service_toggle_status", service_id=self.service.pk))
        self.assertRedirects(resp, self.url("businesses:service_list"))
        self.service.refresh_from_db()
        self.assertFalse(self.service.is_active)

        resp = self.client.post(self.url("businesses:service_toggle_status", service_id=self.service.pk))
        self.service.refresh_from_db()
        self.assertTrue(self.service.is_active)

    def test_manager_can_toggle_status(self):
        self.client.force_login(self.manager)
        resp = self.client.post(self.url("businesses:service_toggle_status", service_id=self.service.pk))
        self.assertRedirects(resp, self.url("businesses:service_list"))
        self.service.refresh_from_db()
        self.assertFalse(self.service.is_active)

    def test_staff_cannot_toggle_status(self):
        self.client.force_login(self.staff)
        resp = self.client.post(self.url("businesses:service_toggle_status", service_id=self.service.pk))
        self.assertEqual(resp.status_code, 403)
        self.service.refresh_from_db()
        self.assertTrue(self.service.is_active)

    def test_get_cannot_toggle_status(self):
        self.client.force_login(self.owner)
        resp = self.client.get(self.url("businesses:service_toggle_status", service_id=self.service.pk))
        self.assertEqual(resp.status_code, 405)
        self.service.refresh_from_db()
        self.assertTrue(self.service.is_active)

    def test_cannot_toggle_other_business_service(self):
        self.client.force_login(self.owner)
        resp = self.client.post(self.url("businesses:service_toggle_status", service_id=self.other_service.pk))
        self.assertEqual(resp.status_code, 404)
        self.other_service.refresh_from_db()
        self.assertTrue(self.other_service.is_active)

    def test_inactive_service_remains_stored(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("businesses:service_toggle_status", service_id=self.service.pk))
        self.assertTrue(Service.objects.filter(pk=self.service.pk).exists())
        self.service.refresh_from_db()
        self.assertFalse(self.service.is_active)
