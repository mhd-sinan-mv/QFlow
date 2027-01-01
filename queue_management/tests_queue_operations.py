from datetime import date
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.db import IntegrityError, transaction
from django.test import Client, TestCase
from django.urls import resolve, reverse

from businesses.models import Business, BusinessMembership, Service

from .models import Customer, QueueSession, QueueTicket
from .services import (
    QueueOperationError,
    call_next_ticket,
    cancel_ticket,
    complete_ticket,
    skip_ticket,
)


class QueueOperationTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(username="qo_owner", password="StrongPass!2345")
        cls.manager = user_model.objects.create_user(username="qo_manager", password="StrongPass!2345")
        cls.staff = user_model.objects.create_user(username="qo_staff", password="StrongPass!2345")
        cls.outsider = user_model.objects.create_user(username="qo_outsider", password="StrongPass!2345")
        cls.inactive = user_model.objects.create_user(username="qo_inactive", password="StrongPass!2345")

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
        BusinessMembership.objects.create(user=cls.owner, business=cls.other_business, role="STAFF", is_active=True)

        cls.service = Service.objects.create(
            business=cls.business, name="General Consultation", estimated_duration=15,
            token_prefix="GEN", is_active=True,
        )
        cls.paused_service = Service.objects.create(
            business=cls.business, name="Paused Service", estimated_duration=10,
            is_active=True,
        )
        cls.closed_service = Service.objects.create(
            business=cls.business, name="Closed Service", estimated_duration=10,
            is_active=True,
        )
        cls.other_service = Service.objects.create(
            business=cls.other_business, name="Other Service", estimated_duration=10,
            token_prefix="OTH", is_active=True,
        )

        cls.session = QueueSession.objects.create(
            service=cls.service, session_date=date(2027, 1, 1),
            status="OPEN", last_token_number=5, max_tokens=10,
        )
        cls.paused_session = QueueSession.objects.create(
            service=cls.paused_service, session_date=date(2027, 1, 1),
            status="PAUSED", last_token_number=2,
        )
        cls.closed_session = QueueSession.objects.create(
            service=cls.closed_service, session_date=date(2027, 1, 1),
            status="CLOSED", last_token_number=2,
        )
        cls.other_session = QueueSession.objects.create(
            service=cls.other_service, session_date=date(2027, 1, 1),
            status="OPEN", last_token_number=2,
        )

        cls.customer = Customer.objects.create(
            business=cls.business, name="Alice", phone="1112223333"
        )
        cls.customer2 = Customer.objects.create(
            business=cls.business, name="Bob", phone="4445556666"
        )
        cls.other_customer = Customer.objects.create(
            business=cls.other_business, name="Carol", phone="7778889999"
        )

    def detail_url(self, session=None, **kwargs):
        kwargs.setdefault("slug", self.business.slug)
        kwargs.setdefault("session_id", (session or self.session).pk)
        return reverse("businesses:session_detail", kwargs=kwargs)

    def op_url(self, name, session=None, ticket=None, **kwargs):
        kwargs.setdefault("slug", self.business.slug)
        kwargs.setdefault("session_id", (session or self.session).pk)
        if ticket is not None:
            kwargs.setdefault("ticket_id", ticket.pk)
        return reverse(f"businesses:{name}", kwargs=kwargs)

    def ticket(self, session=None, token_number=1, status="WAITING", customer=None, created_by=None):
        session = session or self.session
        return QueueTicket.objects.create(
            session=session,
            token_number=token_number,
            status=status,
            customer=customer or (self.other_customer if session.service.business_id == self.other_business.pk else self.customer),
            created_by=created_by or self.staff,
        )

    # --- call next ---
    def test_routes_resolve(self):
        self.assertEqual(
            resolve(f"/businesses/clinic-a/sessions/{self.session.pk}/call-next/").view_name,
            "businesses:call_next_ticket",
        )
        self.assertEqual(
            resolve(
                f"/businesses/clinic-a/sessions/{self.session.pk}/tickets/1/complete/"
            ).view_name,
            "businesses:complete_ticket",
        )

    def test_owner_manager_and_staff_call_oldest_waiting_ticket(self):
        for user in (self.owner, self.manager, self.staff):
            with self.subTest(user=user.username):
                QueueTicket.objects.filter(session=self.session).delete()
                t3 = self.ticket(token_number=3, created_by=self.owner)
                t1 = self.ticket(token_number=1, created_by=self.manager)
                t2 = self.ticket(token_number=2, created_by=self.staff)

                self.client.force_login(user)
                resp = self.client.post(self.op_url("call_next_ticket"))
                self.assertRedirects(resp, self.detail_url(), fetch_redirect_response=False)
                t1.refresh_from_db()
                t2.refresh_from_db()
                t3.refresh_from_db()
                self.assertEqual(t1.status, "SERVING")
                self.assertIsNotNone(t1.called_at)
                self.assertEqual(t1.created_by_id, self.manager.pk)
                self.assertEqual(t2.status, "WAITING")
                self.assertEqual(t3.status, "WAITING")
                self.session.refresh_from_db()
                self.assertEqual(self.session.last_token_number, 5)
                self.assertContains(self.client.get(resp.url), "GEN-001")

    def test_existing_serving_ticket_prevents_another_call(self):
        serving = self.ticket(token_number=1, status="SERVING")
        waiting = self.ticket(token_number=2, status="WAITING")
        self.client.force_login(self.staff)
        resp = self.client.post(self.op_url("call_next_ticket"))
        self.assertRedirects(resp, self.detail_url(), fetch_redirect_response=False)
        self.assertContains(self.client.get(resp.url), "Complete or skip the current customer")
        serving.refresh_from_db()
        waiting.refresh_from_db()
        self.assertEqual(serving.status, "SERVING")
        self.assertEqual(waiting.status, "WAITING")
        self.assertEqual(QueueTicket.objects.filter(session=self.session, status="SERVING").count(), 1)

    def test_empty_queue_call_next_shows_suitable_message(self):
        self.client.force_login(self.staff)
        resp = self.client.post(self.op_url("call_next_ticket"))
        self.assertRedirects(resp, self.detail_url(), fetch_redirect_response=False)
        self.assertContains(self.client.get(resp.url), "No waiting customers")

    def test_call_next_rejected_in_paused_and_closed_sessions(self):
        self.client.force_login(self.owner)
        for session in (self.paused_session, self.closed_session):
            with self.subTest(status=session.status):
                t = self.ticket(session=session, token_number=1)
                resp = self.client.post(self.op_url("call_next_ticket", session=session))
                self.assertRedirects(resp, self.detail_url(session=session), fetch_redirect_response=False)
                self.assertContains(self.client.get(resp.url), "open session")
                t.refresh_from_db()
                self.assertEqual(t.status, "WAITING")

    def test_two_call_next_attempts_cannot_produce_two_serving_tickets(self):
        self.ticket(token_number=1)
        self.ticket(token_number=2)
        self.client.force_login(self.owner)
        first = self.client.post(self.op_url("call_next_ticket"))
        second = self.client.post(self.op_url("call_next_ticket"))
        self.assertEqual(first.status_code, 302)
        self.assertEqual(second.status_code, 302)
        self.assertEqual(QueueTicket.objects.filter(session=self.session, status="SERVING").count(), 1)
        self.assertEqual(
            QueueTicket.objects.get(session=self.session, status="SERVING").token_number, 1
        )

    def test_service_call_next_enforces_single_serving(self):
        self.ticket(token_number=1)
        self.ticket(token_number=2)
        first = call_next_ticket(self.session, self.owner, business=self.business)
        self.assertEqual(first.token_number, 1)
        with self.assertRaises(QueueOperationError):
            call_next_ticket(self.session, self.owner, business=self.business)

    # --- complete ---
    def test_complete_serving_ticket_in_open_and_paused_sessions(self):
        self.client.force_login(self.staff)
        for session in (self.session, self.paused_session):
            with self.subTest(status=session.status):
                t = self.ticket(session=session, token_number=1, status="SERVING", created_by=self.owner)
                resp = self.client.post(
                    self.op_url("complete_ticket", session=session, ticket=t)
                )
                self.assertRedirects(resp, self.detail_url(session=session), fetch_redirect_response=False)
                t.refresh_from_db()
                self.assertEqual(t.status, "COMPLETED")
                self.assertIsNotNone(t.completed_at)
                self.assertEqual(t.created_by_id, self.owner.pk)
                session.refresh_from_db()
                self.assertEqual(session.last_token_number, 5 if session == self.session else 2)

    def test_cannot_complete_non_serving_tickets(self):
        waiting = self.ticket(token_number=1, status="WAITING")
        skipped = self.ticket(token_number=2, status="SKIPPED")
        cancelled = self.ticket(token_number=3, status="CANCELLED")
        completed = self.ticket(token_number=4, status="COMPLETED")
        self.client.force_login(self.manager)
        for t in (waiting, skipped, cancelled, completed):
            with self.subTest(status=t.status):
                resp = self.client.post(self.op_url("complete_ticket", ticket=t))
                self.assertRedirects(resp, self.detail_url(), fetch_redirect_response=False)
                self.assertContains(self.client.get(resp.url), "currently serving")
                t.refresh_from_db()
                self.assertNotEqual(t.status, "COMPLETED" if t != completed else "WAITING")

    def test_cannot_complete_in_closed_session(self):
        t = self.ticket(session=self.closed_session, token_number=1, status="SERVING")
        self.client.force_login(self.owner)
        resp = self.client.post(
            self.op_url("complete_ticket", session=self.closed_session, ticket=t)
        )
        self.assertRedirects(resp, self.detail_url(session=self.closed_session), fetch_redirect_response=False)
        self.assertContains(self.client.get(resp.url), "closed session")
        t.refresh_from_db()
        self.assertEqual(t.status, "SERVING")

    def test_repeated_complete_rejected(self):
        t = self.ticket(token_number=1, status="SERVING")
        self.client.force_login(self.staff)
        self.client.post(self.op_url("complete_ticket", ticket=t))
        resp = self.client.post(self.op_url("complete_ticket", ticket=t))
        self.assertContains(self.client.get(resp.url), "currently serving")
        t.refresh_from_db()
        self.assertEqual(t.status, "COMPLETED")

    def test_stale_ticket_object_rejected_by_complete_service(self):
        stale = self.ticket(token_number=1, status="SERVING")
        QueueTicket.objects.filter(pk=stale.pk).update(status="COMPLETED")
        with self.assertRaises(QueueOperationError):
            complete_ticket(stale, self.owner, business=self.business)

    def test_stale_ticket_objects_rejected_by_skip_and_cancel_services(self):
        serving = self.ticket(token_number=1, status="SERVING")
        waiting = self.ticket(token_number=2, status="WAITING")
        QueueTicket.objects.filter(pk=serving.pk).update(status="COMPLETED")
        QueueTicket.objects.filter(pk=waiting.pk).update(status="CANCELLED")
        with self.assertRaises(QueueOperationError):
            skip_ticket(serving, self.owner, business=self.business)
        with self.assertRaises(QueueOperationError):
            cancel_ticket(waiting, self.owner, business=self.business)

    def test_call_next_concrete_integrity_and_update_failures_are_safe(self):
        waiting = self.ticket(token_number=1, status="WAITING")
        with patch(
            "queue_management.services.QueueTicket.objects.filter",
            side_effect=IntegrityError("UNIQUE constraint failed"),
        ):
            with self.assertRaises(QueueOperationError) as ctx:
                call_next_ticket(self.session, self.owner, business=self.business)
        self.assertIn("already being served", str(ctx.exception))
        self.assertEqual(
            QueueTicket.objects.filter(session=self.session, status="SERVING").count(), 0
        )

        class ZeroUpdateQuerySet:
            def exists(self):
                return False

            def order_by(self, *args):
                return self

            def first(self):
                return waiting

            def update(self, **kwargs):
                return 0

        with patch(
            "queue_management.services.QueueTicket.objects.filter",
            return_value=ZeroUpdateQuerySet(),
        ):
            with self.assertRaises(QueueOperationError) as ctx:
                call_next_ticket(self.session, self.owner, business=self.business)
        self.assertIn("changed while calling", str(ctx.exception))
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, "WAITING")

    # --- skip ---
    def test_skip_serving_ticket_in_open_and_paused_sessions(self):
        self.client.force_login(self.manager)
        for session in (self.session, self.paused_session):
            with self.subTest(status=session.status):
                t = self.ticket(session=session, token_number=1, status="SERVING")
                resp = self.client.post(self.op_url("skip_ticket", session=session, ticket=t))
                self.assertRedirects(resp, self.detail_url(session=session), fetch_redirect_response=False)
                t.refresh_from_db()
                self.assertEqual(t.status, "SKIPPED")
                self.assertIsNone(t.completed_at)
                self.assertFalse(
                    QueueTicket.objects.filter(session=session, status="WAITING", pk=t.pk).exists()
                )

    def test_cannot_skip_non_serving_tickets(self):
        for status in ("WAITING", "COMPLETED", "SKIPPED", "CANCELLED"):
            with self.subTest(status=status):
                t = self.ticket(token_number=1, status=status)
                self.client.force_login(self.staff)
                resp = self.client.post(self.op_url("skip_ticket", ticket=t))
                self.assertContains(self.client.get(resp.url), "currently serving")
                t.refresh_from_db()
                self.assertEqual(t.status, status)
                t.delete()

    def test_cannot_skip_in_closed_session(self):
        t = self.ticket(session=self.closed_session, token_number=1, status="SERVING")
        self.client.force_login(self.owner)
        resp = self.client.post(
            self.op_url("skip_ticket", session=self.closed_session, ticket=t)
        )
        self.assertContains(self.client.get(resp.url), "closed session")
        t.refresh_from_db()
        self.assertEqual(t.status, "SERVING")

    def test_repeated_skip_rejected(self):
        t = self.ticket(token_number=1, status="SERVING")
        self.client.force_login(self.staff)
        self.client.post(self.op_url("skip_ticket", ticket=t))
        resp = self.client.post(self.op_url("skip_ticket", ticket=t))
        self.assertContains(self.client.get(resp.url), "currently serving")
        t.refresh_from_db()
        self.assertEqual(t.status, "SKIPPED")

    # --- cancel ---
    def test_cancel_waiting_ticket_in_open_and_paused_sessions(self):
        self.client.force_login(self.staff)
        for session in (self.session, self.paused_session):
            with self.subTest(status=session.status):
                t = self.ticket(session=session, token_number=1, status="WAITING")
                resp = self.client.post(
                    self.op_url("cancel_ticket", session=session, ticket=t)
                )
                self.assertRedirects(resp, self.detail_url(session=session), fetch_redirect_response=False)
                t.refresh_from_db()
                self.assertEqual(t.status, "CANCELLED")

    def test_cannot_cancel_non_waiting_tickets(self):
        for status in ("SERVING", "COMPLETED", "SKIPPED", "CANCELLED"):
            with self.subTest(status=status):
                t = self.ticket(token_number=1, status=status)
                self.client.force_login(self.staff)
                resp = self.client.post(self.op_url("cancel_ticket", ticket=t))
                self.assertContains(self.client.get(resp.url), "waiting ticket")
                t.refresh_from_db()
                self.assertEqual(t.status, status)
                t.delete()

    def test_cannot_cancel_in_closed_session(self):
        t = self.ticket(session=self.closed_session, token_number=1, status="WAITING")
        self.client.force_login(self.owner)
        resp = self.client.post(
            self.op_url("cancel_ticket", session=self.closed_session, ticket=t)
        )
        self.assertContains(self.client.get(resp.url), "closed session")
        t.refresh_from_db()
        self.assertEqual(t.status, "WAITING")

    def test_repeated_cancel_rejected(self):
        t = self.ticket(token_number=1, status="WAITING")
        self.client.force_login(self.staff)
        self.client.post(self.op_url("cancel_ticket", ticket=t))
        resp = self.client.post(self.op_url("cancel_ticket", ticket=t))
        self.assertContains(self.client.get(resp.url), "waiting ticket")
        t.refresh_from_db()
        self.assertEqual(t.status, "CANCELLED")

    # --- security and isolation ---
    def test_cross_business_ticket_and_session_ids_rejected(self):
        a_ticket = self.ticket(token_number=1, status="WAITING")
        b_ticket = self.ticket(session=self.other_session, token_number=1, status="WAITING")
        self.client.force_login(self.owner)

        # B's ticket through A's session URL.
        self.assertEqual(
            self.client.post(
                self.op_url("cancel_ticket", ticket=b_ticket)
            ).status_code,
            404,
        )
        # A's ticket through B's session URL is rejected by tenant scoping.
        self.assertEqual(
            self.client.post(
                self.op_url("cancel_ticket", session=self.other_session, ticket=a_ticket)
            ).status_code,
            404,
        )
        # OWNER in B cannot use A's session/ticket through B's URL.
        self.client.force_login(self.outsider)
        self.assertEqual(
            self.client.post(
                self.op_url(
                    "cancel_ticket",
                    slug=self.other_business.slug,
                    session=self.other_session,
                    ticket=a_ticket,
                )
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.post(
                self.op_url(
                    "call_next_ticket",
                    slug=self.other_business.slug,
                    session=self.session,
                )
            ).status_code,
            404,
        )
        a_ticket.refresh_from_db()
        b_ticket.refresh_from_db()
        self.assertEqual(a_ticket.status, "WAITING")
        self.assertEqual(b_ticket.status, "WAITING")

    def test_inactive_non_member_and_anonymous_denied(self):
        waiting = self.ticket(token_number=1)
        serving = self.ticket(token_number=2, status="SERVING")
        endpoints = [
            ("call_next_ticket", {}),
            ("complete_ticket", {"ticket": serving}),
            ("skip_ticket", {"ticket": serving}),
            ("cancel_ticket", {"ticket": waiting}),
        ]
        stranger = get_user_model().objects.create_user(username="qo_stranger", password="StrongPass!2345")
        for user in (self.inactive, self.outsider, stranger):
            self.client.force_login(user)
            for name, kwargs in endpoints:
                with self.subTest(user=user.username, endpoint=name):
                    self.assertEqual(self.client.post(self.op_url(name, **kwargs)).status_code, 404)

        self.client.logout()
        for name, kwargs in endpoints:
            with self.subTest(endpoint=name):
                resp = self.client.post(self.op_url(name, **kwargs))
                self.assertEqual(resp.status_code, 302)
                self.assertIn("/accounts/login/?next=", resp.url)

    def test_get_requests_cannot_mutate_and_csrf_enforced(self):
        waiting = self.ticket(token_number=1)
        serving = self.ticket(token_number=2, status="SERVING")
        endpoints = [
            ("call_next_ticket", {}),
            ("complete_ticket", {"ticket": serving}),
            ("skip_ticket", {"ticket": serving}),
            ("cancel_ticket", {"ticket": waiting}),
        ]
        self.client.force_login(self.owner)
        for name, kwargs in endpoints:
            with self.subTest(endpoint=name):
                self.assertEqual(self.client.get(self.op_url(name, **kwargs)).status_code, 405)

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.owner)
        for name, kwargs in endpoints:
            with self.subTest(csrf_endpoint=name):
                self.assertEqual(
                    csrf_client.post(self.op_url(name, **kwargs)).status_code, 403
                )
        waiting.refresh_from_db()
        serving.refresh_from_db()
        self.assertEqual(waiting.status, "WAITING")
        self.assertEqual(serving.status, "SERVING")

    def test_forged_post_fields_cannot_manipulate_records(self):
        waiting = self.ticket(token_number=1, status="WAITING", created_by=self.manager)
        forged = {
            "business": str(self.other_business.pk),
            "session": str(self.other_session.pk),
            "status": "COMPLETED",
            "created_by": str(self.owner.pk),
            "token_number": "99",
        }
        self.client.force_login(self.staff)

        resp = self.client.post(self.op_url("call_next_ticket"), forged)
        self.assertRedirects(resp, self.detail_url(), fetch_redirect_response=False)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, "SERVING")
        self.assertEqual(waiting.token_number, 1)
        self.assertEqual(waiting.created_by_id, self.manager.pk)
        self.assertEqual(waiting.session_id, self.session.pk)

        resp = self.client.post(self.op_url("complete_ticket", ticket=waiting), forged)
        self.assertRedirects(resp, self.detail_url(), fetch_redirect_response=False)
        waiting.refresh_from_db()
        self.assertEqual(waiting.status, "COMPLETED")
        self.assertEqual(waiting.token_number, 1)
        self.assertEqual(waiting.created_by_id, self.manager.pk)

    # --- integrity and UI ---
    def test_one_serving_ticket_constraint_still_enforced(self):
        first = self.ticket(token_number=1, status="SERVING")
        second = self.ticket(token_number=2, status="WAITING")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                QueueTicket.objects.filter(pk=second.pk).update(status="SERVING")
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                QueueTicket.objects.bulk_create([
                    QueueTicket(
                        session=self.other_session,
                        customer=self.other_customer,
                        token_number=99,
                        status="SERVING",
                    ),
                    QueueTicket(
                        session=self.other_session,
                        customer=self.other_customer,
                        token_number=100,
                        status="SERVING",
                    ),
                ])
        first.refresh_from_db()
        second.refresh_from_db()
        self.assertEqual(first.status, "SERVING")
        self.assertEqual(second.status, "WAITING")

    def test_invalid_transitions_leave_records_and_counter_unchanged(self):
        waiting = self.ticket(token_number=1, status="WAITING")
        self.client.force_login(self.staff)
        before = list(
            QueueTicket.objects.filter(session=self.session).values_list("pk", "status", "token_number")
        )
        self.client.post(self.op_url("complete_ticket", ticket=waiting))
        self.client.post(self.op_url("skip_ticket", ticket=waiting))
        self.session.refresh_from_db()
        after = list(
            QueueTicket.objects.filter(session=self.session).values_list("pk", "status", "token_number")
        )
        self.assertEqual(before, after)
        self.assertEqual(self.session.last_token_number, 5)

    def test_session_detail_shows_live_queue_and_state_valid_controls(self):
        serving = self.ticket(token_number=1, status="SERVING")
        waiting = self.ticket(token_number=2, status="WAITING")
        self.ticket(token_number=3, status="COMPLETED")
        self.ticket(token_number=4, status="SKIPPED")
        self.ticket(token_number=5, status="CANCELLED")
        self.client.force_login(self.staff)

        resp = self.client.get(self.detail_url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "GEN-001")
        self.assertContains(resp, "GEN-002")
        self.assertContains(resp, "Total issued tokens: 5")
        self.assertContains(resp, "Completed: 1")
        self.assertContains(resp, "Skipped: 1")
        self.assertContains(resp, "Cancelled: 1")
        self.assertContains(resp, self.op_url("call_next_ticket"))
        self.assertContains(resp, self.op_url("complete_ticket", ticket=serving))
        self.assertContains(resp, self.op_url("skip_ticket", ticket=serving))
        self.assertContains(resp, self.op_url("cancel_ticket", ticket=waiting))

        paused_resp = self.client.get(self.detail_url(session=self.paused_session))
        self.assertNotContains(paused_resp, self.op_url("call_next_ticket", session=self.paused_session))

        closed_t = self.ticket(session=self.closed_session, token_number=1, status="SERVING")
        closed_resp = self.client.get(self.detail_url(session=self.closed_session))
        self.assertNotContains(closed_resp, self.op_url("call_next_ticket", session=self.closed_session))
        self.assertNotContains(
            closed_resp,
            self.op_url("complete_ticket", session=self.closed_session, ticket=closed_t),
        )
