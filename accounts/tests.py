from django.contrib.auth import SESSION_KEY, get_user_model
from django.test import TestCase
from django.urls import resolve, reverse

from businesses.models import Business, BusinessMembership


class AuthURLTests(TestCase):
    def test_auth_urls_resolve(self):
        self.assertEqual(resolve('/accounts/register/').view_name, 'accounts:register')
        self.assertEqual(resolve('/accounts/login/').view_name, 'accounts:login')
        self.assertEqual(resolve('/accounts/logout/').view_name, 'accounts:logout')
        self.assertEqual(resolve('/accounts/home/').view_name, 'accounts:home')

    def test_reverse_urls(self):
        self.assertEqual(reverse('accounts:register'), '/accounts/register/')
        self.assertEqual(reverse('accounts:login'), '/accounts/login/')
        self.assertEqual(reverse('accounts:logout'), '/accounts/logout/')
        self.assertEqual(reverse('accounts:home'), '/accounts/home/')


class RegistrationTests(TestCase):
    def valid_payload(self, **overrides):
        payload = {
            'username': 'newuser',
            'email': 'NewUser@Example.com',
            'password1': 'StrongPass!2345',
            'password2': 'StrongPass!2345',
        }
        payload.update(overrides)
        return payload

    def test_register_page_renders(self):
        response = self.client.get(reverse('accounts:register'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Create your QFlow account')
        self.assertContains(response, 'csrfmiddlewaretoken')

    def test_successful_registration_creates_user_and_redirects_to_login(self):
        response = self.client.post(reverse('accounts:register'), self.valid_payload())
        self.assertRedirects(response, reverse('accounts:login'))

        user = get_user_model().objects.get(username='newuser')
        self.assertEqual(user.email, 'newuser@example.com')
        self.assertTrue(user.check_password('StrongPass!2345'))
        self.assertNotEqual(user.password, 'StrongPass!2345')
        self.assertTrue(user.is_active)
        self.assertFalse(user.is_staff)
        self.assertFalse(user.is_superuser)

    def test_registration_does_not_create_business_or_membership(self):
        self.client.post(reverse('accounts:register'), self.valid_payload())
        self.assertEqual(get_user_model().objects.count(), 1)
        self.assertEqual(Business.objects.count(), 0)
        self.assertEqual(BusinessMembership.objects.count(), 0)

    def test_password_mismatch_rejected(self):
        response = self.client.post(reverse('accounts:register'), self.valid_payload(password2='DifferentPass!2345'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(get_user_model().objects.count(), 0)
        form = response.context['form']
        self.assertIn('password2', form.errors)

    def test_invalid_password_rejected(self):
        response = self.client.post(reverse('accounts:register'), self.valid_payload(
            username='weakuser',
            password1='12345678',
            password2='12345678',
        ))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(get_user_model().objects.filter(username='weakuser').exists())
        self.assertIn('password2', response.context['form'].errors)

    def test_duplicate_username_rejected(self):
        get_user_model().objects.create_user(username='newuser', email='first@example.com', password='StrongPass!2345')
        response = self.client.post(reverse('accounts:register'), self.valid_payload(email='second@example.com'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(get_user_model().objects.filter(username='newuser').count(), 1)
        self.assertIn('username', response.context['form'].errors)

    def test_duplicate_email_rejected_case_insensitive(self):
        get_user_model().objects.create_user(username='first', email='newuser@example.com', password='StrongPass!2345')
        response = self.client.post(reverse('accounts:register'), self.valid_payload(username='second', email='NEWUSER@EXAMPLE.COM'))
        self.assertEqual(response.status_code, 200)
        self.assertFalse(get_user_model().objects.filter(username='second').exists())
        self.assertIn('email', response.context['form'].errors)

    def test_required_fields_validated(self):
        response = self.client.post(reverse('accounts:register'), {})
        self.assertEqual(response.status_code, 200)
        form = response.context['form']
        self.assertIn('username', form.errors)
        self.assertIn('email', form.errors)
        self.assertIn('password1', form.errors)
        self.assertIn('password2', form.errors)
        self.assertEqual(get_user_model().objects.count(), 0)

    def test_authenticated_user_redirected_from_register(self):
        user = get_user_model().objects.create_user(username='u1', email='u1@example.com', password='StrongPass!2345')
        self.client.force_login(user)
        response = self.client.get(reverse('accounts:register'))
        self.assertRedirects(response, reverse('accounts:home'))


class LoginTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='loginuser',
            email='login@example.com',
            password='StrongPass!2345',
        )

    def test_login_page_renders(self):
        response = self.client.get(reverse('accounts:login'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Sign in')
        self.assertContains(response, 'csrfmiddlewaretoken')

    def test_successful_login(self):
        response = self.client.post(reverse('accounts:login'), {
            'username': 'loginuser',
            'password': 'StrongPass!2345',
        })
        self.assertRedirects(response, reverse('accounts:home'))
        self.assertIn(SESSION_KEY, self.client.session)
        self.assertEqual(int(self.client.session['_auth_user_id']), self.user.pk)

    def test_invalid_credentials_rejected(self):
        response = self.client.post(reverse('accounts:login'), {
            'username': 'loginuser',
            'password': 'wrong-password',
        })
        self.assertEqual(response.status_code, 200)
        self.assertNotIn(SESSION_KEY, self.client.session)
        form = response.context['form']
        self.assertTrue(form.non_field_errors())

    def test_authenticated_user_redirected_from_login(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('accounts:login'))
        self.assertRedirects(response, reverse('accounts:home'))

    def test_login_redirects_to_safe_next_destination(self):
        response = self.client.post(reverse('accounts:login') + '?next=/accounts/home/', {
            'username': 'loginuser',
            'password': 'StrongPass!2345',
            'next': '/accounts/home/',
        })
        self.assertRedirects(response, '/accounts/home/')

    def test_login_ignores_unsafe_next_destination(self):
        response = self.client.post(reverse('accounts:login') + '?next=https://evil.example/phish', {
            'username': 'loginuser',
            'password': 'StrongPass!2345',
            'next': 'https://evil.example/phish',
        })
        self.assertRedirects(response, reverse('accounts:home'))


class LogoutTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='logoutuser',
            email='logout@example.com',
            password='StrongPass!2345',
        )

    def test_post_logout_clears_session_and_redirects(self):
        self.client.force_login(self.user)
        self.assertIn(SESSION_KEY, self.client.session)

        response = self.client.post(reverse('accounts:logout'))
        self.assertRedirects(response, reverse('accounts:login'))
        self.assertNotIn(SESSION_KEY, self.client.session)

    def test_get_logout_not_allowed(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('accounts:logout'))
        self.assertEqual(response.status_code, 405)
        # session should still be authenticated
        self.assertIn(SESSION_KEY, self.client.session)


class ProtectedPageTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='homeuser',
            email='home@example.com',
            password='StrongPass!2345',
        )

    def test_anonymous_user_redirected_to_login(self):
        response = self.client.get(reverse('accounts:home'))
        self.assertRedirects(response, '/accounts/login/?next=/accounts/home/')

    def test_authenticated_user_can_access_home(self):
        self.client.force_login(self.user)
        response = self.client.get(reverse('accounts:home'))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, 'Welcome to QFlow')
        self.assertContains(response, 'homeuser')

    def test_root_redirects_to_home(self):
        response = self.client.get('/')
        self.assertRedirects(response, reverse('accounts:home'), fetch_redirect_response=False)

    def test_public_login_page_is_accessible_anonymously(self):
        response = self.client.get(reverse('accounts:login'))
        self.assertEqual(response.status_code, 200)
