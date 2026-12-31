from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase

from .models import Business, BusinessMembership, Service
from .utils import normalize_phone


class PhoneNormalizationTests(TestCase):
    def test_normalize_phone(self):
        self.assertEqual(normalize_phone('+1 (234) 567-8900'), '+12345678900')
        self.assertEqual(normalize_phone(' 123.456.7890 '), '1234567890')


class BusinessSlugTests(TestCase):
    def _create_business(self, name, **kwargs):
        defaults = {
            'name': name,
            'business_type': 'Clinic',
            'phone': '1234567890',
        }
        defaults.update(kwargs)
        return Business.objects.create(**defaults)

    def test_duplicate_names_receive_unique_slugs(self):
        first = self._create_business('City Dental', phone='1234567890')
        second = self._create_business('City Dental', phone='1234567891')
        third = self._create_business('City Dental', phone='1234567892')

        self.assertEqual(
            [first.slug, second.slug, third.slug],
            ['city-dental', 'city-dental-2', 'city-dental-3'],
        )

    def test_existing_slug_is_not_changed_when_name_is_edited(self):
        business = self._create_business('City Dental')
        business.name = 'City Dental Care'
        business.save()
        business.refresh_from_db()

        self.assertEqual(business.slug, 'city-dental')

    def test_explicit_slug_is_respected_and_avoided_by_generated_slugs(self):
        first = self._create_business('Alpha', slug='alpha')
        second = self._create_business('Alpha')

        self.assertEqual(first.slug, 'alpha')
        self.assertEqual(second.slug, 'alpha-2')

    def test_non_latin_and_long_names(self):
        business = self._create_business('日本語クリニック')
        self.assertEqual(business.slug, 'business')

        long_name = 'A' * 150
        long_first = self._create_business(long_name, phone='1234567890')
        long_second = self._create_business(long_name, phone='1234567891')

        self.assertEqual(len(long_first.slug), 50)
        self.assertEqual(len(long_second.slug), 50)
        self.assertNotEqual(long_first.slug, long_second.slug)

    def test_phone_is_normalized_on_save_and_full_clean(self):
        business = Business(
            name='Phone Clinic',
            business_type='Clinic',
            phone='+1 (234) 567-8900',
        )
        business.full_clean()
        business.save()
        self.assertEqual(business.phone, '+12345678900')

    def test_invalid_phone_rejected(self):
        business = Business(
            name='Bad Phone',
            business_type='Clinic',
            phone='not-a-phone',
        )
        with self.assertRaises(ValidationError):
            business.full_clean()


class BusinessMembershipTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='owner', password='test-password-123'
        )
        self.business = Business.objects.create(
            name='Clinic One', business_type='Clinic', phone='1234567890'
        )
        self.other_business = Business.objects.create(
            name='Clinic Two', business_type='Clinic', phone='1234567891'
        )

    def test_unique_membership_per_user_and_business(self):
        BusinessMembership.objects.create(
            user=self.user, business=self.business, role='OWNER'
        )
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                BusinessMembership.objects.create(
                    user=self.user, business=self.business, role='STAFF'
                )

    def test_user_can_belong_to_multiple_businesses_with_inactive_membership(self):
        BusinessMembership.objects.create(
            user=self.user, business=self.business, role='OWNER'
        )
        membership = BusinessMembership.objects.create(
            user=self.user,
            business=self.other_business,
            role='STAFF',
            is_active=False,
        )
        self.assertEqual(self.user.business_memberships.count(), 2)
        self.assertFalse(membership.is_active)

    def test_invalid_role_rejected_by_validation_and_database(self):
        invalid = BusinessMembership(
            user=self.user, business=self.business, role='SUPERADMIN'
        )
        with self.assertRaises(ValidationError):
            invalid.full_clean()

        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                BusinessMembership.objects.bulk_create([invalid])


class ServiceTokenPrefixTests(TestCase):
    def setUp(self):
        self.business = Business.objects.create(
            name='Clinic One', business_type='Clinic', phone='1234567890'
        )
        self.other_business = Business.objects.create(
            name='Clinic Two', business_type='Clinic', phone='1234567891'
        )

    def _service(self, name, prefix='', business=None):
        return Service(
            business=business or self.business,
            name=name,
            estimated_duration=30,
            token_prefix=prefix,
        )

    def test_valid_prefixes_pass_validation(self):
        for prefix in ('DENT', 'LAB', 'HAIR-2', 'A1', 'X-1-Y', ''):
            service = self._service('Service', prefix)
            service.full_clean()

    def test_invalid_prefixes_fail_validation(self):
        for prefix in ('dent', 'DENT 1', '-DENT', 'DENT-', 'DENT--2', 'A' * 11, 'LAB_1'):
            with self.subTest(prefix=prefix):
                service = self._service('Service', prefix)
                with self.assertRaises(ValidationError):
                    service.full_clean()

    def test_blank_prefix_is_default_and_can_be_shared(self):
        first = self._service('Cleaning')
        first.full_clean()
        first.save()
        second = self._service('X-Ray')
        second.full_clean()
        second.save()

        self.assertEqual(first.token_prefix, '')
        self.assertEqual(second.token_prefix, '')
        self.assertEqual(
            list(Service.objects.values_list('token_prefix', flat=True)),
            ['', ''],
        )

    def test_prefix_unique_within_business_enforced_at_database_level(self):
        first = self._service('Cleaning', 'DENT')
        first.full_clean()
        first.save()

        duplicate = self._service('X-Ray', 'DENT')
        with self.assertRaises(ValidationError):
            duplicate.full_clean()

        another = self._service('X-Ray', 'LAB')
        another.full_clean()
        another.save()
        with self.assertRaises(IntegrityError):
            with transaction.atomic():
                Service.objects.filter(pk=another.pk).update(token_prefix='DENT')

    def test_same_prefix_allowed_in_different_businesses(self):
        self._service('Cleaning', 'DENT').save()
        other = self._service('Blood Test', 'DENT', business=self.other_business)
        other.full_clean()
        other.save()
        self.assertEqual(Service.objects.filter(token_prefix='DENT').count(), 2)
