from datetime import date, timedelta

from django.contrib.auth import get_user_model
from django.contrib.admin.sites import site as admin_site
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from businesses.models import Business, BusinessMembership, Service

from .models import Customer, OTPVerification, QueueSession, QueueTicket


class QueueModelTestBase(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='staff', password='test-password-123'
        )
        self.superuser = get_user_model().objects.create_superuser(
            username='admin', email='admin@example.com', password='test-password-123'
        )
        self.business = Business.objects.create(
            name='Clinic One', business_type='Clinic', phone='1234567890'
        )
        self.other_business = Business.objects.create(
            name='Clinic Two', business_type='Clinic', phone='1234567891'
        )
        BusinessMembership.objects.create(
            user=self.user, business=self.business, role='STAFF'
        )
        self.service = Service.objects.create(
            business=self.business,
            name='Dental Cleaning',
            estimated_duration=30,
            token_prefix='DENT',
        )
        self.other_service = Service.objects.create(
            business=self.other_business,
            name='Blood Test',
            estimated_duration=15,
            token_prefix='LAB',
        )
        self.session = QueueSession.objects.create(
            service=self.service, session_date=date.today()
        )
        self.other_session = QueueSession.objects.create(
            service=self.other_service, session_date=date.today()
        )
        self.customer = Customer.objects.create(
            business=self.business, name='Alice', phone='1234567890'
        )
        self.other_customer = Customer.objects.create(
            business=self.other_business, name='Bob', phone='1234567890'
        )


class CustomerAndOTPTests(QueueModelTestBase):
    def test_same_phone_allowed_in_different_businesses_but_unique_within_one(self):
        self.assertEqual(self.customer.phone, self.other_customer.phone)
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Customer.objects.create(
                    business=self.business, name='Duplicate', phone='1234567890'
                )

    def test_customer_phone_normalization(self):
        customer = Customer(
            business=self.business, name='Carol', phone='+1 (555) 123-4567'
        )
        customer.full_clean()
        customer.save()
        self.assertEqual(customer.phone, '+15551234567')

    def test_otp_phone_normalization_and_properties(self):
        future = timezone.now() + timedelta(minutes=5)
        otp = OTPVerification.objects.create(
            business=self.business,
            phone='+1 555-123-4567',
            code_hash='hashed-code',
            expires_at=future,
        )
        self.assertEqual(otp.phone, '+15551234567')
        self.assertFalse(otp.is_expired)
        self.assertFalse(otp.is_verified)
        self.assertFalse(otp.is_consumed)

        otp.verified_at = timezone.now()
        otp.consumed_at = timezone.now()
        self.assertTrue(otp.is_verified)
        self.assertTrue(otp.is_consumed)

        expired = OTPVerification.objects.create(
            business=self.business,
            phone='+15551234567',
            code_hash='hashed-code',
            expires_at=timezone.now() - timedelta(minutes=1),
        )
        self.assertTrue(expired.is_expired)


class QueueSessionTests(QueueModelTestBase):
    def test_one_session_per_service_per_date(self):
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                QueueSession.objects.create(
                    service=self.service, session_date=date.today()
                )

    def test_same_date_allowed_for_different_services(self):
        second_service = Service.objects.create(
            business=self.business, name='X-Ray', estimated_duration=10
        )
        session = QueueSession.objects.create(
            service=second_service, session_date=date.today()
        )
        self.assertEqual(session.status, 'OPEN')
        self.assertEqual(session.last_token_number, 0)

    def test_invalid_status_rejected_by_validation_and_database(self):
        invalid = QueueSession(
            service=self.service, session_date=date.today(), status='ARCHIVED'
        )
        with self.assertRaises(ValidationError):
            invalid.full_clean()

        another_service = Service.objects.create(
            business=self.business, name='X-Ray', estimated_duration=10
        )
        extra_session = QueueSession.objects.create(
            service=another_service, session_date=date.today()
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                QueueSession.objects.filter(pk=extra_session.pk).update(
                    status='ARCHIVED'
                )


class QueueTicketTests(QueueModelTestBase):
    def _ticket(self, token_number=1, customer=None, session=None, **kwargs):
        defaults = {
            'session': session or self.session,
            'customer': customer or self.customer,
            'token_number': token_number,
        }
        defaults.update(kwargs)
        return QueueTicket(**defaults)

    def test_invalid_status_rejected_by_validation_and_database(self):
        invalid = self._ticket(status='CALLED')
        with self.assertRaises(ValidationError):
            invalid.full_clean()

        ticket = self._ticket()
        ticket.full_clean()
        ticket.save()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                QueueTicket.objects.filter(pk=ticket.pk).update(status='CALLED')

    def test_token_number_unique_per_session(self):
        ticket = self._ticket(token_number=1)
        ticket.full_clean()
        ticket.save()

        duplicate = self._ticket(token_number=1)
        with self.assertRaises(ValidationError):
            duplicate.full_clean()

        other_session_ticket = self._ticket(
            token_number=1, session=self.other_session, customer=self.other_customer
        )
        other_session_ticket.full_clean()
        other_session_ticket.save()

    def test_at_most_one_serving_ticket_per_session_at_database_level(self):
        first = self._ticket(token_number=1)
        first.full_clean()
        first.save()
        second = self._ticket(token_number=2)
        second.full_clean()
        second.save()

        QueueTicket.objects.bulk_create([
            QueueTicket(
                session=self.session,
                customer=first.customer,
                token_number=99,
                status='SERVING',
            )
        ])
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                QueueTicket.objects.bulk_create([
                    QueueTicket(
                        session=self.session,
                        customer=second.customer,
                        token_number=100,
                        status='SERVING',
                    )
                ])

        QueueTicket.objects.filter(token_number=99).delete()
        QueueTicket.objects.filter(pk=first.pk).update(status='SERVING')
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                QueueTicket.objects.filter(pk=second.pk).update(status='SERVING')

    def test_cross_business_customer_rejected_by_validation_and_save(self):
        invalid = self._ticket(customer=self.other_customer)
        with self.assertRaises(ValidationError):
            invalid.full_clean()
        with self.assertRaises(ValidationError):
            invalid.save()

    def test_created_by_optional_and_set_null_on_staff_deletion(self):
        online_ticket = self._ticket(token_number=1, created_by=None)
        online_ticket.full_clean()
        online_ticket.save()
        self.assertIsNone(online_ticket.created_by)
        self.assertIsNotNone(online_ticket.booking_reference)

        walk_in_ticket = self._ticket(token_number=2, created_by=self.user)
        walk_in_ticket.full_clean()
        walk_in_ticket.save()
        self.assertEqual(walk_in_ticket.created_by, self.user)

        self.user.delete()
        walk_in_ticket.refresh_from_db()
        self.assertIsNone(walk_in_ticket.created_by)


class AdminSmokeTests(QueueModelTestBase):
    def test_admin_pages_load_for_all_registered_models(self):
        self.client.force_login(self.superuser)
        models = (
            get_user_model(),
            Business,
            BusinessMembership,
            Service,
            Customer,
            OTPVerification,
            QueueSession,
            QueueTicket,
        )
        for model in models:
            with self.subTest(model=model.__name__):
                app_label = model._meta.app_label
                model_name = model._meta.model_name
                self.assertIn(model, admin_site._registry)
                changelist = reverse(f'admin:{app_label}_{model_name}_changelist')
                add_view = reverse(f'admin:{app_label}_{model_name}_add')
                self.assertEqual(self.client.get(changelist).status_code, 200)
                self.assertEqual(self.client.get(add_view).status_code, 200)

    def test_admin_rejects_cross_business_ticket(self):
        self.client.force_login(self.superuser)
        url = reverse('admin:queue_management_queueticket_add')
        response = self.client.post(url, {
            'session': self.session.pk,
            'customer': self.other_customer.pk,
            'token_number': 1,
            'status': 'WAITING',
        })
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'same business')
        self.assertEqual(QueueTicket.objects.count(), 0)
