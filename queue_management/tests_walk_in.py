import uuid
from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, OperationalError, transaction
from django.test import Client, TestCase
from django.urls import resolve, reverse

from businesses.models import Business, BusinessMembership, Service

from .forms import WalkInRegistrationForm
from .models import Customer, QueueSession, QueueTicket
from .utils import DEFAULT_TOKEN_PREFIX, format_token_display


class WalkInTokenTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(username="wi_owner", password="StrongPass!2345")
        cls.manager = user_model.objects.create_user(username="wi_manager", password="StrongPass!2345")
        cls.staff = user_model.objects.create_user(username="wi_staff", password="StrongPass!2345")
        cls.outsider = user_model.objects.create_user(username="wi_outsider", password="StrongPass!2345")
        cls.inactive = user_model.objects.create_user(username="wi_inactive", password="StrongPass!2345")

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

        cls.service = Service.objects.create(
            business=cls.business, name="General Consultation", estimated_duration=15,
            token_prefix="CON", is_active=True,
        )
        cls.no_prefix_service = Service.objects.create(
            business=cls.business, name="Pharmacy", estimated_duration=5,
            token_prefix="", is_active=True,
        )
        cls.paused_service = Service.objects.create(
            business=cls.business, name="Paused Service", estimated_duration=10,
            is_active=True,
        )
        cls.closed_service = Service.objects.create(
            business=cls.business, name="Closed Service", estimated_duration=10,
            is_active=True,
        )
        cls.full_service = Service.objects.create(
            business=cls.business, name="Full Service", estimated_duration=10,
            is_active=True,
        )
        cls.other_service = Service.objects.create(
            business=cls.other_business, name="Other Service", estimated_duration=10,
            token_prefix="OTH", is_active=True,
        )

        cls.session = QueueSession.objects.create(
            service=cls.service, session_date=date(2027, 1, 1),
            status="OPEN", max_tokens=2, last_token_number=0,
        )
        cls.no_prefix_session = QueueSession.objects.create(
            service=cls.no_prefix_service, session_date=date(2027, 1, 1),
            status="OPEN",
        )
        cls.paused_session = QueueSession.objects.create(
            service=cls.paused_service, session_date=date(2027, 1, 1),
            status="PAUSED",
        )
        cls.closed_session = QueueSession.objects.create(
            service=cls.closed_service, session_date=date(2027, 1, 1),
            status="CLOSED",
        )
        cls.full_session = QueueSession.objects.create(
            service=cls.full_service, session_date=date(2027, 1, 1),
            status="OPEN", max_tokens=1, last_token_number=1,
        )
        cls.other_session = QueueSession.objects.create(
            service=cls.other_service, session_date=date(2027, 1, 1),
            status="OPEN",
        )

    def url(self, name, **kwargs):
        kwargs.setdefault("slug", self.business.slug)
        return reverse(f"businesses:{name}", kwargs=kwargs)

    def walk_in_url(self, session=None, **kwargs):
        kwargs.setdefault("slug", self.business.slug)
        kwargs.setdefault("session_id", (session or self.session).pk)
        return reverse("businesses:walk_in_register", kwargs=kwargs)

    def payload(self, **overrides):
        data = {"name": "Alice", "phone": "+1 (555) 123-4567"}
        data.update(overrides)
        return data

    # --- routes and access ---
    def test_route_resolves(self):
        url = self.walk_in_url()
        self.assertEqual(
            resolve(f"/businesses/clinic-a/sessions/{self.session.pk}/walk-in/").view_name,
            "businesses:walk_in_register",
        )
        self.assertTrue(url.endswith(f"/walk-in/"))

    def test_owner_manager_staff_can_view_registration_form(self):
        for user in (self.owner, self.manager, self.staff):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                resp = self.client.get(self.walk_in_url())
                self.assertEqual(resp.status_code, 200)
                self.assertContains(resp, "General Consultation")
                self.assertContains(resp, "2027-01-01")
                self.assertContains(resp, "Open")
                self.assertContains(resp, "csrfmiddlewaretoken")
                self.assertContains(resp, 'name="name"')
                self.assertContains(resp, 'name="phone"')

    def test_inactive_non_member_and_anonymous_denied(self):
        stranger = get_user_model().objects.create_user(username="wi_stranger", password="StrongPass!2345")
        for user in (self.inactive, self.outsider, stranger):
            with self.subTest(user=user.username):
                self.client.force_login(user)
                self.assertEqual(self.client.get(self.walk_in_url()).status_code, 404)
                self.assertEqual(
                    self.client.post(self.walk_in_url(), self.payload()).status_code, 404
                )
        self.assertEqual(QueueTicket.objects.count(), 0)

        self.client.logout()
        resp = self.client.get(self.walk_in_url())
        self.assertEqual(resp.status_code, 302)
        self.assertIn("/accounts/login/?next=", resp.url)

    def test_cross_business_session_id_rejected(self):
        self.client.force_login(self.owner)
        self.assertEqual(
            self.client.get(self.walk_in_url(session=self.other_session)).status_code, 404
        )
        self.assertEqual(
            self.client.post(
                self.walk_in_url(session=self.other_session), self.payload()
            ).status_code,
            404,
        )
        # OWNER in B attempting to use A's session ID through B's URL.
        self.client.force_login(self.outsider)
        self.assertEqual(
            self.client.post(
                self.walk_in_url(
                    slug=self.other_business.slug,
                    session_id=self.session.pk,
                ),
                self.payload(),
            ).status_code,
            404,
        )
        self.assertEqual(QueueTicket.objects.count(), 0)

    # --- customer handling ---
    def test_new_customer_created_with_normalized_phone(self):
        self.client.force_login(self.staff)
        resp = self.client.post(self.walk_in_url(), self.payload(name="Alice Smith"))
        self.assertRedirects(resp, self.url("session_detail", session_id=self.session.pk))
        customer = Customer.objects.get(business=self.business, phone="+15551234567")
        self.assertEqual(customer.name, "Alice Smith")
        self.assertEqual(Customer.objects.count(), 1)

    def test_existing_customer_reused_by_normalized_phone(self):
        self.client.force_login(self.staff)
        self.client.post(self.walk_in_url(), self.payload(name="Alice"))
        first = Customer.objects.get(business=self.business)
        self.client.post(self.walk_in_url(), self.payload(name="Alice Again", phone="+15551234567"))
        self.assertEqual(Customer.objects.count(), 1)
        self.assertEqual(Customer.objects.get(pk=first.pk).name, "Alice")
        tickets = QueueTicket.objects.filter(session=self.session).order_by("token_number")
        self.assertEqual([t.token_number for t in tickets], [1, 2])
        self.assertEqual({t.customer_id for t in tickets}, {first.pk})

    def test_same_phone_in_two_businesses_creates_separate_customers(self):
        self.client.force_login(self.staff)
        self.client.post(self.walk_in_url(), self.payload())
        self.client.force_login(self.outsider)
        self.client.post(
            self.walk_in_url(session=self.other_session, slug=self.other_business.slug),
            self.payload(name="Bob"),
        )
        self.assertEqual(Customer.objects.count(), 2)
        a_customer = Customer.objects.get(business=self.business, phone="+15551234567")
        b_customer = Customer.objects.get(business=self.other_business, phone="+15551234567")
        self.assertNotEqual(a_customer.pk, b_customer.pk)
        self.assertEqual(a_customer.name, "Alice")
        self.assertEqual(b_customer.name, "Bob")
        self.assertEqual(
            QueueTicket.objects.get(session=self.session).customer_id, a_customer.pk
        )
        self.assertEqual(
            QueueTicket.objects.get(session=self.other_session).customer_id, b_customer.pk
        )

    def test_invalid_phone_and_name_rejected(self):
        self.client.force_login(self.staff)
        for bad_phone in ("", "abc", "123", "+1 (555) 123-45678901234"):
            with self.subTest(phone=bad_phone):
                resp = self.client.post(self.walk_in_url(), self.payload(phone=bad_phone))
                self.assertEqual(resp.status_code, 200)
                self.assertIn("phone", resp.context["form"].errors)
        resp = self.client.post(self.walk_in_url(), self.payload(name="   "))
        self.assertEqual(resp.status_code, 200)
        self.assertIn("name", resp.context["form"].errors)
        self.assertEqual(Customer.objects.count(), 0)
        self.assertEqual(QueueTicket.objects.count(), 0)
        self.session.refresh_from_db()
        self.assertEqual(self.session.last_token_number, 0)

    def test_concurrent_customer_creation_integrity_error_reuses_customer(self):
        # Simulates a stale first read followed by a concurrent insert that
        # triggers unique_customer_per_business; the savepoint lets us recover.
        Customer.objects.create(
            business=self.business, name="Concurrent Winner", phone="+15551234567"
        )
        real_filter = Customer.objects.filter
        calls = {"count": 0}

        def stale_first_read(*args, **kwargs):
            calls["count"] += 1
            if calls["count"] == 1:
                return Customer.objects.none()
            return real_filter(*args, **kwargs)

        self.client.force_login(self.staff)
        with patch("queue_management.utils.Customer.objects.filter", side_effect=stale_first_read):
            resp = self.client.post(self.walk_in_url(), self.payload())
        self.assertRedirects(resp, self.url("session_detail", session_id=self.session.pk))
        self.assertEqual(Customer.objects.filter(business=self.business).count(), 1)
        self.assertEqual(Customer.objects.get(business=self.business).name, "Concurrent Winner")
        ticket = QueueTicket.objects.get(session=self.session)
        self.assertEqual(ticket.token_number, 1)
        self.session.refresh_from_db()
        self.assertEqual(self.session.last_token_number, 1)

    # --- token generation ---
    def test_owner_manager_and_staff_can_generate_waiting_ticket(self):
        for user in (self.owner, self.manager, self.staff):
            with self.subTest(user=user.username):
                QueueSession.objects.filter(pk=self.session.pk).update(last_token_number=0)
                self.session.refresh_from_db()
                expected = self.session.last_token_number + 1
                self.client.force_login(user)
                resp = self.client.post(self.walk_in_url(), self.payload())
                self.assertRedirects(resp, self.url("session_detail", session_id=self.session.pk))
                ticket = QueueTicket.objects.get(session=self.session, token_number=expected)
                self.assertEqual(ticket.status, "WAITING")
                self.assertEqual(ticket.created_by_id, user.pk)
                self.assertEqual(ticket.customer.business_id, self.business.pk)
                self.assertIsInstance(ticket.booking_reference, uuid.UUID)
                self.session.refresh_from_db()
                self.assertEqual(self.session.last_token_number, expected)
                ticket.delete()

    def test_token_numbers_increment_and_prefix_displayed(self):
        self.client.force_login(self.staff)
        first = self.client.post(self.walk_in_url(), self.payload(name="First"))
        self.assertRedirects(first, self.url("session_detail", session_id=self.session.pk), fetch_redirect_response=False)
        self.assertContains(self.client.get(first.url), "CON-001")

        second = self.client.post(self.walk_in_url(), self.payload(name="Second", phone="9876543210"))
        self.assertRedirects(second, self.url("session_detail", session_id=self.session.pk), fetch_redirect_response=False)
        self.assertContains(self.client.get(second.url), "CON-002")
        self.assertEqual(
            list(QueueTicket.objects.filter(session=self.session).values_list("token_number", flat=True)),
            [1, 2],
        )
        self.session.refresh_from_db()
        self.assertEqual(self.session.last_token_number, 2)

    def test_empty_prefix_uses_defined_fallback(self):
        self.assertEqual(format_token_display(self.no_prefix_service, 1), f"{DEFAULT_TOKEN_PREFIX}-001")
        self.assertEqual(format_token_display(self.service, 12), "CON-012")
        self.client.force_login(self.staff)
        resp = self.client.post(
            self.walk_in_url(session=self.no_prefix_session), self.payload()
        )
        self.assertRedirects(
            resp,
            self.url("session_detail", session_id=self.no_prefix_session.pk),
            fetch_redirect_response=False,
        )
        self.assertContains(self.client.get(resp.url), f"{DEFAULT_TOKEN_PREFIX}-001")
        ticket = QueueTicket.objects.get(session=self.no_prefix_session)
        self.assertEqual(ticket.token_number, 1)

    def test_token_number_session_status_and_reference_cannot_be_manipulated(self):
        self.client.force_login(self.staff)
        resp = self.client.post(
            self.walk_in_url(),
            self.payload(
                token_number="99",
                session=str(self.other_session.pk),
                status="COMPLETED",
                booking_reference=str(uuid.uuid4()),
                created_by=str(self.manager.pk),
                business=str(self.other_business.pk),
            ),
        )
        self.assertRedirects(resp, self.url("session_detail", session_id=self.session.pk))
        ticket = QueueTicket.objects.get()
        self.assertEqual(ticket.session_id, self.session.pk)
        self.assertEqual(ticket.token_number, 1)
        self.assertEqual(ticket.status, "WAITING")
        self.assertEqual(ticket.created_by_id, self.staff.pk)
        self.assertIsInstance(ticket.booking_reference, uuid.UUID)
        self.session.refresh_from_db()
        self.assertEqual(self.session.last_token_number, 1)

    # --- session restrictions ---
    def test_paused_closed_and_full_sessions_reject_generation(self):
        self.client.force_login(self.owner)
        for session, expected_text in (
            (self.paused_session, "paused"),
            (self.closed_session, "closed"),
            (self.full_session, "maximum token limit"),
        ):
            with self.subTest(status=session.status):
                get_resp = self.client.get(self.walk_in_url(session=session))
                self.assertEqual(get_resp.status_code, 200)
                self.assertNotContains(get_resp, 'name="name"')
                self.assertContains(get_resp, expected_text)

                post_resp = self.client.post(self.walk_in_url(session=session), self.payload())
                self.assertEqual(post_resp.status_code, 200)
                self.assertContains(post_resp, expected_text)
                self.assertFalse(QueueTicket.objects.filter(session=session).exists())
                session.refresh_from_db()
                self.assertEqual(session.last_token_number, 1 if session.status == "OPEN" else 0)

        # A full session's counter does not advance.
        self.full_session.refresh_from_db()
        self.assertEqual(self.full_session.last_token_number, 1)

    def test_max_tokens_enforced_between_requests(self):
        self.client.force_login(self.staff)
        self.client.post(self.walk_in_url(), self.payload(name="First"))
        self.client.post(self.walk_in_url(), self.payload(name="Second", phone="9876543210"))
        self.assertEqual(QueueTicket.objects.filter(session=self.session).count(), 2)
        full_resp = self.client.post(
            self.walk_in_url(), self.payload(name="Third", phone="5554443333")
        )
        self.assertEqual(full_resp.status_code, 200)
        self.assertContains(full_resp, "maximum token limit")
        self.session.refresh_from_db()
        self.assertEqual(self.session.last_token_number, 2)

    def test_session_detail_hides_walk_in_link_when_not_permitted(self):
        self.client.force_login(self.staff)
        self.assertContains(
            self.client.get(self.url("session_detail", session_id=self.session.pk)),
            self.walk_in_url(),
        )
        for session in (self.paused_session, self.closed_session, self.full_session):
            self.assertNotContains(
                self.client.get(self.url("session_detail", session_id=session.pk)),
                self.walk_in_url(session=session),
            )

    def test_csrf_required_for_walk_in_post(self):
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.staff)
        resp = csrf_client.post(self.walk_in_url(), self.payload())
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(QueueTicket.objects.count(), 0)

    # --- atomicity and constraints ---
    def test_failed_ticket_creation_does_not_advance_counter_or_leave_customer(self):
        self.client.force_login(self.staff)
        with patch(
            "queue_management.utils.QueueTicket.objects.create",
            side_effect=IntegrityError("simulated ticket insert failure"),
        ):
            resp = self.client.post(self.walk_in_url(), self.payload())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "concurrent update")
        self.session.refresh_from_db()
        self.assertEqual(self.session.last_token_number, 0)
        self.assertEqual(QueueTicket.objects.count(), 0)
        self.assertEqual(Customer.objects.count(), 0)

    def test_sqlite_write_lock_contention_is_handled_gracefully(self):
        self.client.force_login(self.staff)
        with patch(
            "queue_management.utils.QueueTicket.objects.create",
            side_effect=OperationalError("database is locked"),
        ):
            resp = self.client.post(self.walk_in_url(), self.payload())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "queue is busy")
        self.session.refresh_from_db()
        self.assertEqual(self.session.last_token_number, 0)
        self.assertEqual(QueueTicket.objects.count(), 0)

    def test_existing_database_constraints_still_enforced(self):
        customer = Customer.objects.create(business=self.business, name="Existing", phone="5551112222")
        QueueTicket.objects.create(
            session=self.session, customer=customer, token_number=1,
        )
        # bulk_create bypasses QueueTicket.save()/full_clean() to hit the DB constraint.
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                QueueTicket.objects.bulk_create([
                    QueueTicket(session=self.session, customer=customer, token_number=1)
                ])
        with self.assertRaises(ValidationError):
            QueueTicket(session=self.session, customer=customer, token_number=2, status="CALLED").full_clean()
