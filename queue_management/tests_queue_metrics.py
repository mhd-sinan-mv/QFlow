from datetime import date, timedelta
from datetime import timezone as dt_timezone
from zoneinfo import ZoneInfo

from django.contrib.auth import get_user_model
from django.db import connection
from django.test import TestCase
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from django.utils import timezone

from businesses.models import Business, BusinessMembership, Service

from .models import Customer, QueueSession, QueueTicket
from .queue_metrics import (
    RECENT_COMPLETED_SAMPLE_LIMIT,
    build_session_queue_metrics,
    calculate_waiting_eta,
    get_average_service_minutes,
    get_remaining_serving_minutes,
    get_serving_elapsed_minutes,
    get_waiting_position,
)


class QueueMetricsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        user_model = get_user_model()
        cls.owner = user_model.objects.create_user(username="qm_owner", password="StrongPass!2345")
        cls.staff = user_model.objects.create_user(username="qm_staff", password="StrongPass!2345")

        cls.business = Business.objects.create(
            name="Clinic A", business_type="Clinic", phone="1111111111",
            time_zone="Asia/Kolkata",
        )
        cls.other_business = Business.objects.create(
            name="Clinic B", business_type="Clinic", phone="2222222222",
            time_zone="America/New_York",
        )
        BusinessMembership.objects.create(user=cls.owner, business=cls.business, role="OWNER", is_active=True)
        BusinessMembership.objects.create(user=cls.staff, business=cls.business, role="STAFF", is_active=True)
        BusinessMembership.objects.create(user=cls.owner, business=cls.other_business, role="OWNER", is_active=True)

        cls.service = Service.objects.create(
            business=cls.business, name="General", estimated_duration=15,
            token_prefix="GEN", is_active=True,
        )
        cls.service2 = Service.objects.create(
            business=cls.business, name="Lab", estimated_duration=40,
            token_prefix="LAB", is_active=True,
        )
        cls.no_estimate_service = Service.objects.create(
            business=cls.business, name="Unknown", estimated_duration=0,
            token_prefix="UNK", is_active=True,
        )
        cls.other_service = Service.objects.create(
            business=cls.other_business, name="External", estimated_duration=7,
            token_prefix="EXT", is_active=True,
        )

        cls.session = QueueSession.objects.create(
            service=cls.service, session_date=date(2027, 1, 1),
            status="OPEN", last_token_number=0,
        )
        cls.earlier_session = QueueSession.objects.create(
            service=cls.service, session_date=date(2026, 12, 30),
            status="CLOSED", last_token_number=0,
        )
        cls.service2_session = QueueSession.objects.create(
            service=cls.service2, session_date=date(2027, 1, 1),
            status="OPEN", last_token_number=0,
        )
        cls.unknown_session = QueueSession.objects.create(
            service=cls.no_estimate_service, session_date=date(2027, 1, 1),
            status="OPEN", last_token_number=0,
        )
        cls.other_session = QueueSession.objects.create(
            service=cls.other_service, session_date=date(2027, 1, 1),
            status="OPEN", last_token_number=0,
        )

        cls.customer = Customer.objects.create(business=cls.business, name="Alice", phone="1112223333")
        cls.customer2 = Customer.objects.create(business=cls.business, name="Bob", phone="4445556666")
        cls.other_customer = Customer.objects.create(business=cls.other_business, name="Carol", phone="7778889999")

    def detail_url(self, session=None, **kwargs):
        kwargs.setdefault("slug", self.business.slug)
        kwargs.setdefault("session_id", (session or self.session).pk)
        return reverse("businesses:session_detail", kwargs=kwargs)

    def make_ticket(
        self, session=None, token_number=1, status="WAITING", *, customer=None,
        called_at=None, completed_at=None,
    ):
        session = session or self.session
        return QueueTicket.objects.create(
            session=session,
            token_number=token_number,
            status=status,
            customer=customer or (
                self.other_customer
                if session.service.business_id == self.other_business.pk
                else self.customer
            ),
            created_by=self.staff,
            called_at=called_at,
            completed_at=completed_at,
        )

    def make_completed(self, service=None, session=None, token_number=1, minutes=15, *, now=None):
        """Create a completed ticket with a valid historical duration."""
        service = service or self.service
        session = session or (
            self.earlier_session if service == self.service else QueueSession.objects.create(
                service=service, session_date=date(2026, 12, 30), status="CLOSED"
            )
        )
        end = now or timezone.now()
        start = end - timedelta(minutes=minutes)
        return self.make_ticket(
            session=session, token_number=token_number, status="COMPLETED",
            called_at=start, completed_at=end,
        )

    def session_tickets(self, session=None):
        return list(
            (session or self.session).tickets.order_by("token_number", "pk")
        )

    # --- queue position ---
    def test_waiting_position_fifo_and_excluded_statuses(self):
        t1 = self.make_ticket(token_number=1, status="COMPLETED")
        t2 = self.make_ticket(token_number=2, status="SERVING")
        t3 = self.make_ticket(token_number=3, status="WAITING")
        t4 = self.make_ticket(token_number=4, status="WAITING")
        t5 = self.make_ticket(token_number=5, status="CANCELLED")
        t6 = self.make_ticket(token_number=6, status="WAITING")
        t7 = self.make_ticket(token_number=7, status="SKIPPED")
        t8 = self.make_ticket(token_number=8, status="WAITING")

        tickets = self.session_tickets()
        waiting = [t for t in tickets if t.status == "WAITING"]
        expected = {t3.pk: 1, t4.pk: 2, t6.pk: 3, t8.pk: 4}
        for ticket in tickets:
            self.assertEqual(
                get_waiting_position(ticket, waiting_tickets=waiting),
                expected.get(ticket.pk),
            )
            self.assertEqual(get_waiting_position(ticket), expected.get(ticket.pk))

        metrics = build_session_queue_metrics(self.session, tickets=tickets)
        self.assertEqual(
            [(e["ticket"].pk, e["position"]) for e in metrics["waiting_entries"]],
            [(t3.pk, 1), (t4.pk, 2), (t6.pk, 3), (t8.pk, 4)],
        )
        self.assertEqual(get_waiting_position(None), None)

    def test_position_calculations_are_session_specific(self):
        t1 = self.make_ticket(session=self.session, token_number=1, status="WAITING")
        t2 = self.make_ticket(session=self.session, token_number=3, status="WAITING")
        other1 = self.make_ticket(session=self.earlier_session, token_number=1, status="WAITING")
        other2 = self.make_ticket(session=self.earlier_session, token_number=2, status="WAITING")

        self.assertEqual(get_waiting_position(t1), 1)
        self.assertEqual(get_waiting_position(t2), 2)
        self.assertEqual(get_waiting_position(other1), 1)
        self.assertEqual(get_waiting_position(other2), 2)
        self.assertEqual(len(build_session_queue_metrics(self.session)["waiting_entries"]), 2)

    # --- historical duration ---
    def test_average_duration_uses_completed_tickets_with_valid_timestamps(self):
        self.service.estimated_duration = 99
        self.service.save(update_fields=["estimated_duration"])
        self.make_completed(service=self.service, token_number=1, minutes=10)
        self.make_completed(service=self.service, token_number=2, minutes=20)
        self.assertAlmostEqual(get_average_service_minutes(self.service), 15.0)

    def test_missing_and_invalid_timestamps_are_ignored(self):
        self.make_ticket(token_number=1, status="COMPLETED", called_at=None, completed_at=timezone.now())
        self.make_ticket(token_number=2, status="COMPLETED", called_at=timezone.now(), completed_at=None)
        now = timezone.now()
        self.make_ticket(
            token_number=3, status="COMPLETED",
            called_at=now, completed_at=now - timedelta(minutes=5),
        )
        self.make_ticket(
            token_number=4, status="COMPLETED",
            called_at=now - timedelta(minutes=500), completed_at=now,
        )
        self.make_ticket(
            token_number=5, status="COMPLETED",
            called_at=now, completed_at=now,
        )
        self.make_completed(token_number=6, minutes=12, now=now)
        self.assertAlmostEqual(get_average_service_minutes(self.service), 12.0)

    def test_historical_sample_is_bounded(self):
        now = timezone.now()
        for i in range(1, RECENT_COMPLETED_SAMPLE_LIMIT + 6):
            self.make_completed(
                token_number=i, minutes=30,
                now=now - timedelta(days=RECENT_COMPLETED_SAMPLE_LIMIT + 6 - i),
            )
        for i in range(1, 6):
            self.make_completed(token_number=100 + i, minutes=10, now=now + timedelta(minutes=i))
        # Oldest 5 are excluded; sample of 50 = 45 x 30 min + 5 x 10 min.
        expected = (45 * 30 + 5 * 10) / 50
        self.assertAlmostEqual(get_average_service_minutes(self.service), expected)
        self.assertAlmostEqual(get_average_service_minutes(self.service, sample_limit=3), 10.0)

    def test_durations_are_isolated_by_service_and_business(self):
        now = timezone.now()
        self.make_completed(service=self.service, token_number=1, minutes=15, now=now)
        self.make_completed(service=self.service2, token_number=1, minutes=40, now=now)
        self.make_completed(service=self.other_service, token_number=1, minutes=7, now=now)
        self.service.estimated_duration = 99
        self.service2.estimated_duration = 99
        self.other_service.estimated_duration = 99
        for service in (self.service, self.service2, self.other_service):
            service.save(update_fields=["estimated_duration"])

        self.assertAlmostEqual(get_average_service_minutes(self.service), 15.0)
        self.assertAlmostEqual(get_average_service_minutes(self.service2), 40.0)
        self.assertAlmostEqual(get_average_service_minutes(self.other_service), 7.0)

    def test_fallback_uses_existing_service_estimated_duration(self):
        self.assertEqual(get_average_service_minutes(self.service2), 40.0)
        self.assertIsNone(get_average_service_minutes(self.no_estimate_service))
        self.assertIsNone(get_average_service_minutes(None))

    # --- serving remaining and ETA ---
    def test_eta_without_serving_customer(self):
        self.make_completed(token_number=1, minutes=15)
        t3 = self.make_ticket(token_number=3, status="WAITING")
        t4 = self.make_ticket(token_number=4, status="WAITING")
        t5 = self.make_ticket(token_number=5, status="WAITING")
        tickets = self.session_tickets()
        metrics = build_session_queue_metrics(self.session, tickets=tickets)
        self.assertEqual(metrics["average_minutes"], 15.0)
        self.assertEqual([e["eta_minutes"] for e in metrics["waiting_entries"]], [0, 15, 30])
        self.assertEqual(calculate_waiting_eta(t3, position=1, average_minutes=15), 0)
        self.assertEqual(calculate_waiting_eta(t4, position=2, average_minutes=15), 15)
        self.assertEqual(calculate_waiting_eta(t5, position=3, average_minutes=15), 30)

    def test_eta_with_serving_customer_accounts_for_elapsed_time(self):
        now = timezone.now()
        self.make_completed(token_number=1, minutes=15, now=now - timedelta(minutes=1))
        serving = self.make_ticket(
            token_number=2, status="SERVING", called_at=now - timedelta(minutes=10),
        )
        self.make_ticket(token_number=3, status="WAITING")
        self.make_ticket(token_number=4, status="WAITING")
        waiting3 = self.make_ticket(token_number=5, status="WAITING")

        metrics = build_session_queue_metrics(self.session, now=now)
        self.assertEqual(metrics["serving_elapsed_minutes"], 10)
        self.assertAlmostEqual(metrics["average_minutes"], 15.0)
        self.assertEqual([e["eta_minutes"] for e in metrics["waiting_entries"]], [5, 20, 35])
        self.assertEqual(
            calculate_waiting_eta(
                waiting3, position=3, average_minutes=15, serving_remaining_minutes=5
            ),
            35,
        )
        self.assertAlmostEqual(get_remaining_serving_minutes(serving, 15, now=now), 5.0)

    def test_remaining_serving_time_never_negative_and_is_capped(self):
        now = timezone.now()
        serving = self.make_ticket(
            token_number=1, status="SERVING", called_at=now - timedelta(minutes=45),
        )
        self.assertEqual(get_remaining_serving_minutes(serving, 15, now=now), 0.0)
        serving.called_at = now
        self.assertEqual(get_remaining_serving_minutes(serving, 15, now=now), 15.0)
        self.assertEqual(get_remaining_serving_minutes(serving, 120, now=now), 60.0)
        serving.called_at = None
        self.assertEqual(get_remaining_serving_minutes(serving, 15, now=now), 15.0)
        self.assertEqual(get_serving_elapsed_minutes(serving, now=now), None)
        serving.called_at = now + timedelta(minutes=5)
        self.assertEqual(get_remaining_serving_minutes(serving, 15, now=now), 15.0)
        self.assertEqual(get_serving_elapsed_minutes(serving, now=now), None)
        self.assertEqual(get_remaining_serving_minutes(None, 15), 0.0)

        waiting = self.make_ticket(token_number=2, status="WAITING")
        # ETA never becomes negative even when the current customer is overdue.
        self.assertEqual(
            calculate_waiting_eta(
                waiting, position=1, average_minutes=15, serving_remaining_minutes=0,
            ),
            0,
        )
        self.assertEqual(
            calculate_waiting_eta(
                waiting, position=2, average_minutes=15, serving_remaining_minutes=0,
            ),
            15,
        )

    def test_unknown_eta_when_no_estimate_is_available(self):
        waiting = self.make_ticket(session=self.unknown_session, token_number=1, status="WAITING")
        metrics = build_session_queue_metrics(self.unknown_session)
        self.assertIsNone(metrics["average_minutes"])
        self.assertIsNone(metrics["waiting_entries"][0]["eta_minutes"])
        self.assertIsNone(calculate_waiting_eta(waiting, position=1, average_minutes=None))
        self.assertIsNone(calculate_waiting_eta(waiting, position=1, average_minutes=0))
        serving = self.make_ticket(token_number=2, status="SERVING", called_at=timezone.now())
        self.assertIsNone(calculate_waiting_eta(serving, position=1, average_minutes=15))

    def test_timezone_aware_calculations_and_business_local_display(self):
        now = timezone.now()
        kolkata = ZoneInfo("Asia/Kolkata")
        called_kolkata = now.astimezone(kolkata) - timedelta(minutes=10)
        serving = self.make_ticket(
            token_number=1, status="SERVING", called_at=called_kolkata,
        )
        self.assertAlmostEqual(get_serving_elapsed_minutes(serving, now=now), 10.0)
        naive_called = (now - timedelta(minutes=10)).replace(tzinfo=None)
        serving.called_at = naive_called
        self.assertAlmostEqual(get_serving_elapsed_minutes(serving, now=now), 10.0)

        serving.called_at = called_kolkata
        serving.save(update_fields=["called_at"])
        metrics = build_session_queue_metrics(self.session, now=now)
        self.assertEqual(metrics["serving_called_local"].utcoffset(), timedelta(hours=5, minutes=30))
        self.assertEqual(metrics["serving_called_local"].tzinfo, kolkata)

    # --- integration ---
    def test_session_detail_displays_position_eta_and_serving_elapsed(self):
        now = timezone.now()
        self.make_completed(token_number=1, minutes=15, now=now - timedelta(minutes=1))
        self.make_ticket(token_number=2, status="SERVING", called_at=now - timedelta(minutes=10))
        self.make_ticket(token_number=3, status="WAITING")
        self.make_ticket(token_number=4, status="WAITING")
        self.make_ticket(token_number=5, status="WAITING")
        self.client.force_login(self.staff)
        resp = self.client.get(self.detail_url())
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "GEN-002")
        self.assertContains(resp, "elapsed 10 min")
        self.assertContains(resp, "Position")
        self.assertContains(resp, "Estimated wait (approx.)")
        self.assertContains(resp, "approximate, not guaranteed")
        self.assertContains(resp, "~5 min")
        self.assertContains(resp, "~20 min")
        self.assertContains(resp, "~35 min")
        expected_local = (now - timedelta(minutes=10)).astimezone(
            ZoneInfo("Asia/Kolkata")
        ).strftime("%H:%M %Z")
        self.assertEqual(resp.context["serving_called_local_text"], expected_local)
        self.assertContains(resp, f"called at {expected_local}")
        self.assertNotContains(resp, self.customer.phone)
        self.assertNotContains(resp, self.customer.name)

    def test_session_detail_shows_clear_unavailable_message(self):
        self.make_ticket(session=self.unknown_session, token_number=1, status="WAITING")
        self.client.force_login(self.owner)
        resp = self.client.get(self.detail_url(session=self.unknown_session))
        self.assertEqual(resp.status_code, 200)
        self.assertContains(resp, "ETA unavailable — insufficient service history.")
        self.assertNotContains(resp, "0 min")
        self.assertContains(resp, "UNK-001")

    def test_session_detail_hides_private_customer_details_and_enforces_tenant_scope(self):
        self.make_ticket(token_number=1, status="WAITING")
        self.make_ticket(session=self.other_session, token_number=1, status="WAITING")
        self.client.force_login(self.staff)
        resp = self.client.get(self.detail_url())
        self.assertContains(resp, "GEN-001")
        self.assertNotContains(resp, "EXT-001")
        self.assertNotContains(resp, self.customer.phone)
        self.assertEqual(self.client.get(self.detail_url(session=self.other_session)).status_code, 404)

    def test_existing_queue_operations_still_work_and_counters_unchanged(self):
        now = timezone.now()
        self.make_completed(token_number=1, minutes=15, now=now - timedelta(minutes=1))
        t2 = self.make_ticket(token_number=2, status="WAITING")
        t3 = self.make_ticket(token_number=3, status="WAITING")
        QueueSession.objects.filter(pk=self.session.pk).update(last_token_number=3)
        self.client.force_login(self.staff)

        call_resp = self.client.post(reverse(
            "businesses:call_next_ticket",
            kwargs={"slug": self.business.slug, "session_id": self.session.pk},
        ))
        self.assertRedirects(call_resp, self.detail_url(), fetch_redirect_response=False)
        t2.refresh_from_db()
        self.assertEqual(t2.status, "SERVING")
        complete_resp = self.client.post(reverse(
            "businesses:complete_ticket",
            kwargs={
                "slug": self.business.slug,
                "session_id": self.session.pk,
                "ticket_id": t2.pk,
            },
        ))
        self.assertRedirects(complete_resp, self.detail_url(), fetch_redirect_response=False)
        t2.refresh_from_db()
        self.assertEqual(t2.status, "COMPLETED")
        self.assertEqual(get_waiting_position(t3), 1)
        self.session.refresh_from_db()
        self.assertEqual(self.session.last_token_number, 3)

    def test_query_count_is_constant_regardless_of_waiting_ticket_count(self):
        now = timezone.now()
        self.make_completed(token_number=1, minutes=15, now=now - timedelta(minutes=1))
        for i in range(2, 6):
            self.make_ticket(token_number=i, status="WAITING")
        self.client.force_login(self.staff)

        with CaptureQueriesContext(connection) as baseline:
            self.client.get(self.detail_url())
        for i in range(6, 26):
            self.make_ticket(token_number=i, status="WAITING")
        with CaptureQueriesContext(connection) as larger:
            self.client.get(self.detail_url())

        self.assertEqual(len(baseline), len(larger))
        self.assertLess(len(larger), 10)
        self.assertTrue(
            any(f"LIMIT {RECENT_COMPLETED_SAMPLE_LIMIT}" in q["sql"] for q in larger)
        )
