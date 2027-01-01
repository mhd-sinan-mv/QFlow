from datetime import date, datetime, timezone as dt_timezone
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import resolve, reverse
from django.utils import timezone

from businesses.models import Business, BusinessMembership, Service

from .models import QueueSession
from .utils import get_business_local_date, get_business_timezone


class BusinessLocalDateTests(TestCase):
    def test_zoneinfo_returns_configured_timezone(self):
        kolkata = Business.objects.create(
            name="Kolkata Clinic", business_type="Clinic", phone="1111111111",
            time_zone="Asia/Kolkata",
        )
        london = Business.objects.create(
            name="London Clinic", business_type="Clinic", phone="2222222222",
            time_zone="Europe/London",
        )
        self.assertEqual(str(get_business_timezone(kolkata)), "Asia/Kolkata")
        self.assertEqual(str(get_business_timezone(london)), "Europe/London")

    def test_same_utc_instant_produces_different_local_dates(self):
        kolkata = Business.objects.create(
            name="Kolkata Clinic", business_type="Clinic", phone="1111111111",
            time_zone="Asia/Kolkata",
        )
        new_york = Business.objects.create(
            name="New York Clinic", business_type="Clinic", phone="2222222222",
            time_zone="America/New_York",
        )
        instant = datetime(2027, 1, 1, 20, 30, tzinfo=dt_timezone.utc)
        self.assertEqual(get_business_local_date(kolkata, at=instant), date(2027, 1, 2))
        self.assertEqual(get_business_local_date(new_york, at=instant), date(2027, 1, 1))

        # Naive datetimes are interpreted as UTC rather than server-local time.
        self.assertEqual(
            get_business_local_date(kolkata, at=datetime(2027, 1, 1, 20, 30)),
            date(2027, 1, 2),
        )

    def test_invalid_stored_timezone_falls_back_to_default(self):
        business = Business.objects.create(
            name="Broken TZ", business_type="Clinic", phone="1111111111",
        )
        Business.objects.filter(pk=business.pk).update(time_zone="Invalid/Zone")
        business.refresh_from_db()
        instant = datetime(2027, 1, 1, 20, 30, tzinfo=dt_timezone.utc)
        self.assertEqual(get_business_local_date(business, at=instant), date(2027, 1, 2))


class SessionManagementTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(username="sess_owner", password="StrongPass!2345")
        cls.manager = user_model.objects.create_user(username="sess_manager", password="StrongPass!2345")
        cls.staff = user_model.objects.create_user(username="sess_staff", password="StrongPass!2345")
        cls.outsider = user_model.objects.create_user(username="sess_outsider", password="StrongPass!2345")
        cls.inactive = user_model.objects.create_user(username="sess_inactive", password="StrongPass!2345")

        cls.business = Business.objects.create(
            name="Clinic A", business_type="Clinic", phone="1111111111",
            time_zone="Asia/Kolkata",
        )
        cls.other_business = Business.objects.create(
            name="Clinic B", business_type="Clinic", phone="2222222222",
            time_zone="America/New_York",
        )
        BusinessMembership.objects.create(user=cls.owner, business=cls.business, role="OWNER", is_active=True)
        BusinessMembership.objects.create(user=cls.manager, business=cls.business, role="MANAGER", is_active=True)
        BusinessMembership.objects.create(user=cls.staff, business=cls.business, role="STAFF", is_active=True)
        BusinessMembership.objects.create(user=cls.inactive, business=cls.business, role="STAFF", is_active=False)
        BusinessMembership.objects.create(user=cls.outsider, business=cls.other_business, role="OWNER", is_active=True)
        # Owner has only STAFF role in B -> can view B's sessions but cannot modify them.
        BusinessMembership.objects.create(user=cls.owner, business=cls.other_business, role="STAFF", is_active=True)

        cls.service = Service.objects.create(
            business=cls.business, name="General Consultation", estimated_duration=15,
            token_prefix="CON", is_active=True,
        )
        cls.second_service = Service.objects.create(
            business=cls.business, name="Dental Cleaning", estimated_duration=30,
            token_prefix="DENT", is_active=True,
        )
        cls.free_service = Service.objects.create(
            business=cls.business, name="Pharmacy", estimated_duration=5,
            token_prefix="PHARM", is_active=True,
        )
        cls.inactive_service = Service.objects.create(
            business=cls.business, name="Closed Service", estimated_duration=10,
            is_active=False,
        )
        cls.other_service = Service.objects.create(
            business=cls.other_business, name="Other Service", estimated_duration=10,
            token_prefix="OTH", is_active=True,
        )
        cls.other_free_service = Service.objects.create(
            business=cls.other_business, name="Other Pharmacy", estimated_duration=5,
            token_prefix="OPHM", is_active=True,
        )

        cls.today_a = get_business_local_date(cls.business)
        cls.today_b = get_business_local_date(cls.other_business)
        cls.session = QueueSession.objects.create(
            service=cls.service, session_date=cls.today_a, status="OPEN",
            max_tokens=40, last_token_number=3,
        )
        cls.paused_session = QueueSession.objects.create(
            service=cls.second_service, session_date=cls.today_a, status="PAUSED",
        )
        cls.other_session = QueueSession.objects.create(
            service=cls.other_service, session_date=cls.today_b, status="OPEN",
        )

    def url(self, name, **kwargs):
        kwargs.setdefault("slug", self.business.slug)
        return reverse(f"businesses:{name}", kwargs=kwargs)

    def payload(self, **overrides):
        data = {"service": self.service.pk, "max_tokens": ""}
        data.update(overrides)
        return data

    # --- routes and viewing ---
    def test_routes_resolve(self):
        self.assertEqual(resolve("/businesses/clinic-a/sessions/").view_name, "businesses:session_list")
        self.assertEqual(
            resolve(f"/businesses/clinic-a/sessions/{self.session.pk}/").view_name,
            "businesses:session_detail",
        )
        self.assertEqual(self.url("session_list"), "/businesses/clinic-a/sessions/")

    def test_active_members_can_view_sessions_and_details(self):
        for user in (self.owner, self.manager, self.staff):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                resp = self.client.get(self.url("session_list"))
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, "General Consultation")
                self.assertContains(resp, "Open")
                self.assertContains(resp, "Paused")
                self.assertContains(resp, "40")
                self.assertNotContains(resp, "Other Service")

                detail = self.client.get(self.url("session_detail", session_id=self.session.pk))
                self.assertEqual(detail.status_code, 200)
                self.assertContains(detail, "Clinic A")
                self.assertContains(detail, "General Consultation")
                self.assertContains(detail, self.today_a.isoformat())
                self.assertContains(detail, "Last token number")
                self.assertContains(detail, "3")

    def test_staff_sees_read_only_session_ui(self):
        self.client.force_login(self.staff)
        list_resp = self.client.get(self.url("session_list"))
        self.assertNotContains(list_resp, self.url("session_create"))
        detail = self.client.get(self.url("session_detail", session_id=self.session.pk))
        self.assertNotContains(detail, self.url("session_pause", session_id=self.session.pk))
        self.assertNotContains(detail, self.url("session_close", session_id=self.session.pk))
        self.assertContains(detail, "Back to sessions")

    def test_owner_and_manager_see_management_actions(self):
        for user in (self.owner, self.manager):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertContains(self.client.get(self.url("session_list")), self.url("session_create"))
                detail = self.client.get(self.url("session_detail", session_id=self.session.pk))
                self.assertContains(detail, self.url("session_pause", session_id=self.session.pk))
                self.assertContains(detail, self.url("session_close", session_id=self.session.pk))
                paused = self.client.get(self.url("session_detail", session_id=self.paused_session.pk))
                self.assertContains(paused, self.url("session_resume", session_id=self.paused_session.pk))

    def test_non_member_and_inactive_member_cannot_access_sessions(self):
        stranger = get_user_model().objects.create_user(username="sess_stranger", password="StrongPass!2345")
        for user in (self.outsider, stranger, self.inactive):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(self.url("session_list")).status_code, 404)
                self.assertEqual(
                    self.client.get(self.url("session_detail", session_id=self.session.pk)).status_code,
                    404,
                )

    def test_anonymous_redirected_to_login(self):
        for url in (
            self.url("session_list"),
            self.url("session_create"),
            self.url("session_detail", session_id=self.session.pk),
            self.url("session_pause", session_id=self.session.pk),
        ):
            with self.subTest(url=url):
                resp = self.client.get(url)
                self.assertEqual(resp.status_code, 302)
                self.assertIn("/accounts/login/?next=", resp.url)

    def test_cross_business_session_ids_rejected(self):
        self.client.force_login(self.owner)
        self.assertEqual(
            self.client.get(
                self.url("session_detail", slug=self.other_business.slug, session_id=self.session.pk)
            ).status_code,
            404,
        )
        # Outsider is OWNER in B (so permitted to manage B's sessions), but A's
        # session ID must still be rejected as not belonging to B.
        self.client.force_login(self.outsider)
        for action in ("session_pause", "session_resume", "session_close"):
            with self.subTest(action=action):
                resp = self.client.post(
                    self.url(action, slug=self.other_business.slug, session_id=self.session.pk)
                )
                self.assertEqual(resp.status_code, 404)
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, "OPEN")
        self.client.force_login(self.owner)

        # Through B's URL, owner is STAFF -> can view B's sessions but not modify them.
        self.assertContains(
            self.client.get(self.url("session_list", slug=self.other_business.slug)),
            "Other Service",
        )
        self.assertEqual(
            self.client.post(
                self.url("session_close", slug=self.other_business.slug, session_id=self.other_session.pk)
            ).status_code,
            403,
        )

    def test_session_date_filter(self):
        self.client.force_login(self.owner)
        resp = self.client.get(self.url("session_list"), {"date": "1999-01-01"})
        self.assertEqual(resp.status_code, 200)
        self.assertNotContains(resp, "General Consultation")
        self.assertContains(resp, "No sessions found")

        resp = self.client.get(self.url("session_list"), {"date": self.today_a.isoformat()})
        self.assertContains(resp, "General Consultation")

        resp = self.client.get(self.url("session_list"), {"date": "not-a-date"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context["filter_form"].errors)

    # --- creation ---
    def test_owner_and_manager_can_create_open_session(self):
        for user in (self.owner, self.manager):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                resp = self.client.post(
                    self.url("session_create"),
                    self.payload(service=self.free_service.pk, max_tokens="25"),
                )
                session = QueueSession.objects.get(service=self.free_service)
                self.assertRedirects(
                    resp,
                    self.url("session_detail", session_id=session.pk),
                )
                self.assertEqual(session.session_date, self.today_a)
                self.assertEqual(session.status, "OPEN")
                self.assertEqual(session.last_token_number, 0)
                self.assertEqual(session.max_tokens, 25)
                session.delete()

    def test_staff_cannot_create_session(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url("session_create")).status_code, 403)
        self.assertEqual(self.client.post(self.url("session_create"), self.payload()).status_code, 403)
        self.assertFalse(
            QueueSession.objects.filter(service=self.service, session_date=self.today_a).exclude(
                pk=self.session.pk
            ).exists()
        )

    def test_inactive_service_cannot_receive_session(self):
        self.client.force_login(self.owner)
        resp = self.client.post(self.url("session_create"), self.payload(service=self.inactive_service.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("service", resp.context["form"].errors)
        self.assertFalse(QueueSession.objects.filter(service=self.inactive_service).exists())

    def test_cross_business_service_rejected(self):
        self.client.force_login(self.owner)
        resp = self.client.post(self.url("session_create"), self.payload(service=self.other_service.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("service", resp.context["form"].errors)
        self.assertEqual(QueueSession.objects.filter(service=self.other_service).count(), 1)

    def test_duplicate_service_date_session_rejected_safely(self):
        self.client.force_login(self.owner)
        resp = self.client.post(self.url("session_create"), self.payload(service=self.service.pk))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("service", resp.context["form"].errors)
        self.assertContains(resp, "already exists")
        self.assertEqual(QueueSession.objects.filter(service=self.service).count(), 1)

    def test_invalid_max_tokens_rejected(self):
        self.client.force_login(self.owner)
        for value in ("0", "-5", "not-a-number"):
            with self.subTest(value=value):
                resp = self.client.post(
                    self.url("session_create"),
                    self.payload(service=self.free_service.pk, max_tokens=value),
                )
                self.assertEqual(resp.status_code, 200)
                self.assertIn("max_tokens", resp.context["form"].errors)
        self.assertFalse(QueueSession.objects.filter(service=self.free_service).exists())

    def test_submitted_status_last_token_business_and_date_are_ignored(self):
        self.client.force_login(self.owner)
        resp = self.client.post(
            self.url("session_create"),
            self.payload(
                service=self.free_service.pk,
                status="CLOSED",
                last_token_number="99",
                business=self.other_business.pk,
                session_date="2000-01-01",
            ),
        )
        session = QueueSession.objects.get(service=self.free_service)
        self.assertRedirects(resp, self.url("session_detail", session_id=session.pk))
        self.assertEqual(session.status, "OPEN")
        self.assertEqual(session.last_token_number, 0)
        self.assertEqual(session.service.business_id, self.business.pk)
        self.assertEqual(session.session_date, self.today_a)

    def test_session_creation_uses_business_local_date_not_server_date(self):
        # 20:30 UTC on 2027-01-01 is 2027-01-02 in Kolkata, 2027-01-01 in New York.
        instant = datetime(2027, 1, 1, 20, 30, tzinfo=dt_timezone.utc)
        self.client.force_login(self.owner)
        with patch("queue_management.utils.timezone.now", return_value=instant):
            resp = self.client.post(
                self.url("session_create"),
                self.payload(service=self.free_service.pk, session_date="2000-01-01"),
            )
        session = QueueSession.objects.get(service=self.free_service)
        self.assertRedirects(resp, self.url("session_detail", session_id=session.pk))
        self.assertEqual(session.session_date, date(2027, 1, 2))
        self.assertNotEqual(session.session_date, instant.date())

        # Same instant, New York business (owner is STAFF there -> use outsider as OWNER).
        self.client.force_login(self.outsider)
        with patch("queue_management.utils.timezone.now", return_value=instant):
            resp = self.client.post(
                self.url("session_create", slug=self.other_business.slug),
                {"service": self.other_free_service.pk, "max_tokens": ""},
            )
        self.assertEqual(resp.status_code, 302)
        ny_session = QueueSession.objects.get(
            service=self.other_free_service, session_date=date(2027, 1, 1)
        )
        self.assertEqual(ny_session.session_date, date(2027, 1, 1))
        self.assertEqual(ny_session.status, "OPEN")

    # --- status transitions ---
    def test_open_to_paused_and_paused_to_open(self):
        self.client.force_login(self.owner)
        pause_url = self.url("session_pause", session_id=self.session.pk)
        resume_url = self.url("session_resume", session_id=self.session.pk)

        resp = self.client.post(pause_url)
        self.assertRedirects(resp, self.url("session_detail", session_id=self.session.pk))
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, "PAUSED")

        resp = self.client.post(resume_url)
        self.assertRedirects(resp, self.url("session_detail", session_id=self.session.pk))
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, "OPEN")

    def test_open_to_closed_and_paused_to_closed(self):
        self.client.force_login(self.manager)
        self.client.post(self.url("session_close", session_id=self.session.pk))
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, "CLOSED")

        self.client.post(self.url("session_close", session_id=self.paused_session.pk))
        self.paused_session.refresh_from_db()
        self.assertEqual(self.paused_session.status, "CLOSED")

    def test_closed_session_cannot_be_reopened_or_paused(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("session_close", session_id=self.session.pk))
        for action in ("session_resume", "session_pause", "session_close"):
            with self.subTest(action=action):
                resp = self.client.post(self.url(action, session_id=self.session.pk))
                self.assertEqual(resp.status_code, 403)
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, "CLOSED")
        self.assertEqual(QueueSession.objects.filter(pk=self.session.pk).count(), 1)

    def test_invalid_and_repeated_transitions_rejected(self):
        self.client.force_login(self.owner)
        self.assertEqual(
            self.client.post(self.url("session_resume", session_id=self.session.pk)).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(self.url("session_pause", session_id=self.paused_session.pk)).status_code,
            403,
        )
        self.session.refresh_from_db()
        self.paused_session.refresh_from_db()
        self.assertEqual(self.session.status, "OPEN")
        self.assertEqual(self.paused_session.status, "PAUSED")

    def test_staff_cannot_change_status(self):
        self.client.force_login(self.staff)
        for action in ("session_pause", "session_resume", "session_close"):
            with self.subTest(action=action):
                self.assertEqual(
                    self.client.post(self.url(action, session_id=self.session.pk)).status_code,
                    403,
                )
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, "OPEN")

    def test_get_requests_cannot_change_status(self):
        self.client.force_login(self.owner)
        for action in ("session_pause", "session_resume", "session_close"):
            with self.subTest(action=action):
                self.assertEqual(
                    self.client.get(self.url(action, session_id=self.session.pk)).status_code,
                    405,
                )
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, "OPEN")

    def test_status_change_requires_csrf_token(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        resp = csrf_client.post(self.url("session_pause", session_id=self.session.pk))
        self.assertEqual(resp.status_code, 403)
        self.session.refresh_from_db()
        self.assertEqual(self.session.status, "OPEN")

    def test_existing_session_constraints_still_enforced(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                QueueSession.objects.create(service=self.service, session_date=self.today_a)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                QueueSession.objects.filter(pk=self.session.pk).update(status="ARCHIVED")
