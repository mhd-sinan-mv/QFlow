from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.test import TestCase
from django.urls import resolve, reverse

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


class BusinessURLTests(TestCase):
    def test_business_register_url_resolves(self):
        self.assertEqual(resolve('/businesses/register/').view_name, 'businesses:register')
        self.assertEqual(reverse('businesses:register'), '/businesses/register/')


class BusinessRegistrationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='owner1',
            email='owner1@example.com',
            password='StrongPass!2345',
        )
        self.other_user = get_user_model().objects.create_user(
            username='owner2',
            email='owner2@example.com',
            password='StrongPass!2345',
        )

    def valid_payload(self, **overrides):
        payload = {
            'name': 'Sunrise Dental',
            'business_type': 'Dental clinic',
            'phone': '+1 (555) 111-2222',
            'email': 'clinic@example.com',
            'address': '123 Main St',
            'description': 'Family dental care',
        }
        payload.update(overrides)
        return payload

    def test_anonymous_user_cannot_access_registration_page(self):
        response = self.client.get(reverse('businesses:register'))
        self.assertRedirects(response, '/accounts/login/?next=/businesses/register/')

    def test_anonymous_post_does_not_create_business(self):
        response = self.client.post(reverse('businesses:register'), self.valid_payload())
        self.assertRedirects(response, '/accounts/login/?next=/businesses/register/')
        self.assertEqual(Business.objects.count(), 0)
        self.assertEqual(BusinessMembership.objects.count(), 0)

    def test_authenticated_user_can_access_form(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('businesses:register'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Register a business')
        self.assertContains(response, 'csrfmiddlewaretoken')

    def test_valid_registration_creates_business_and_active_owner_membership(self):
        self.client.force_login(self.user)
        response = self.client.post(reverse('businesses:register'), self.valid_payload())

        business = Business.objects.get(name='Sunrise Dental')
        membership = BusinessMembership.objects.get(user=self.user, business=business)

        self.assertRedirects(response, reverse('businesses:detail', kwargs={'slug': business.slug}))
        self.assertEqual(business.business_type, 'Dental clinic')
        self.assertEqual(business.phone, '+15551112222')  # normalized by model
        self.assertEqual(business.email, 'clinic@example.com')
        self.assertTrue(business.is_active)
        self.assertEqual(membership.role, 'OWNER')
        self.assertTrue(membership.is_active)

    def test_invalid_input_does_not_create_records(self):
        self.client.force_login(self.user)
        payload = self.valid_payload(name='', phone='not-a-phone')
        response = self.client.post(reverse('businesses:register'), payload)

        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertIn('name', form.errors)
        self.assertIn('phone', form.errors)
        self.assertEqual(Business.objects.count(), 0)
        self.assertEqual(BusinessMembership.objects.count(), 0)

    def test_owner_cannot_be_supplied_via_post_data(self):
        self.client.force_login(self.user)
        payload = self.valid_payload()
        payload['user'] = str(self.other_user.pk)
        payload['owner'] = str(self.other_user.pk)

        self.client.post(reverse('businesses:register'), payload)

        business = Business.objects.get(name='Sunrise Dental')
        self.assertEqual(BusinessMembership.objects.count(), 1)
        membership = BusinessMembership.objects.get(business=business)
        self.assertEqual(membership.user, self.user)
        self.assertNotEqual(membership.user, self.other_user)

    def test_user_can_register_more_than_one_business(self):
        self.client.force_login(self.user)
        self.client.post(reverse('businesses:register'), self.valid_payload(name='Clinic One', phone='1111111111'))
        self.client.post(reverse('businesses:register'), self.valid_payload(name='Clinic Two', phone='2222222222'))

        self.assertEqual(Business.objects.count(), 2)
        memberships = BusinessMembership.objects.filter(user=self.user, role='OWNER', is_active=True)
        self.assertEqual(memberships.count(), 2)
        self.assertEqual(memberships.values('business').distinct().count(), 2)

    def test_duplicate_business_names_are_allowed_and_slugs_remain_unique(self):
        self.client.force_login(self.user)
        self.client.post(reverse('businesses:register'), self.valid_payload(name='Same Name', phone='1111111111'))
        self.client.post(reverse('businesses:register'), self.valid_payload(name='Same Name', phone='2222222222'))

        businesses = list(Business.objects.order_by('id'))
        self.assertEqual(len(businesses), 2)
        self.assertNotEqual(businesses[0].slug, businesses[1].slug)

    def test_failed_membership_creation_rolls_back_business_creation(self):
        self.client.force_login(self.user)
        with patch('businesses.views.BusinessMembership.objects.create', side_effect=IntegrityError('boom')):
            response = self.client.post(reverse('businesses:register'), self.valid_payload())

        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'could not be registered')
        self.assertEqual(Business.objects.count(), 0)
        self.assertEqual(BusinessMembership.objects.count(), 0)

    def test_existing_membership_records_not_modified(self):
        self.client.force_login(self.user)
        existing_business = Business.objects.create(name='Existing', business_type='Salon', phone='9999999999')
        existing_membership = BusinessMembership.objects.create(
            user=self.other_user,
            business=existing_business,
            role='MANAGER',
            is_active=True,
        )
        before_joined = existing_membership.joined_at

        self.client.post(reverse('businesses:register'), self.valid_payload(name='New Business', phone='8888888888'))

        existing_membership.refresh_from_db()
        self.assertEqual(existing_membership.user, self.other_user)
        self.assertEqual(existing_membership.role, 'MANAGER')
        self.assertTrue(existing_membership.is_active)
        self.assertEqual(existing_membership.joined_at, before_joined)
        self.assertEqual(BusinessMembership.objects.filter(business=existing_business).count(), 1)

    def test_business_detail_only_visible_to_active_members(self):
        business = Business.objects.create(name='Private Biz', business_type='Clinic', phone='7777777777')
        BusinessMembership.objects.create(user=self.user, business=business, role='OWNER', is_active=True)

        self.client.force_login(self.other_user)
        response = self.client.get(reverse('businesses:detail', kwargs={'slug': business.slug}))
        self.assertEqual(response.status_code, 404)

        self.client.force_login(self.user)
        response = self.client.get(reverse('businesses:detail', kwargs={'slug': business.slug}))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Private Biz')
        self.assertContains(response, 'Owner')
