from django.http import HttpResponse
from django.test import RequestFactory, TestCase, override_settings
from django.urls import include, path, reverse

from django.contrib.auth import get_user_model

from .models import Business, BusinessMembership
from .permissions import (
    PERM_ACCESS_QUEUE_OPERATIONS,
    PERM_EDIT_BUSINESS,
    PERM_MANAGE_BUSINESS_SETTINGS,
    PERM_MANAGE_MEMBERSHIPS,
    PERM_MANAGE_SERVICES,
    PERM_VIEW_BUSINESS,
    PERM_VIEW_OPERATIONAL_INFO,
    ROLE_MANAGER,
    ROLE_OWNER,
    ROLE_STAFF,
    business_permission_required,
    business_role_required,
    get_active_membership,
    get_membership,
    has_business_permission,
    is_active_member,
)


@business_role_required(ROLE_OWNER)
def owner_only_view(request, slug):
    return HttpResponse(f"owner:{request.business_membership.role}")


@business_permission_required(PERM_MANAGE_SERVICES)
def manage_services_view(request, slug):
    return HttpResponse(f"services:{request.business_membership.role}")


@business_permission_required(PERM_MANAGE_BUSINESS_SETTINGS)
def manage_settings_view(request, slug):
    return HttpResponse(f"settings:{request.business_membership.role}")


urlpatterns = [
    path("accounts/", include("accounts.urls")),
    path("test/<slug:slug>/owner/", owner_only_view, name="test-owner-only"),
    path("test/<slug:slug>/services/", manage_services_view, name="test-manage-services"),
    path("test/<slug:slug>/settings/", manage_settings_view, name="test-manage-settings"),
]


@override_settings(ROOT_URLCONF=__name__)
class RBACFoundationTests(TestCase):
    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username="member", email="member@example.com", password="StrongPass!2345"
        )
        self.other_user = get_user_model().objects.create_user(
            username="outsider", email="outsider@example.com", password="StrongPass!2345"
        )
        self.business_a = Business.objects.create(name="Biz A", business_type="Clinic", phone="1111111111")
        self.business_b = Business.objects.create(name="Biz B", business_type="Salon", phone="2222222222")

    def test_get_membership_scoped_to_business(self):
        m_a = BusinessMembership.objects.create(user=self.user, business=self.business_a, role=ROLE_OWNER)
        BusinessMembership.objects.create(user=self.user, business=self.business_b, role=ROLE_STAFF)

        self.assertEqual(get_membership(self.user, self.business_a), m_a)
        self.assertEqual(get_membership(self.user, self.business_b).role, ROLE_STAFF)
        self.assertIsNone(get_membership(self.other_user, self.business_a))
        self.assertIsNone(get_membership(self.user, None))

    def test_active_membership_required(self):
        BusinessMembership.objects.create(
            user=self.user, business=self.business_a, role=ROLE_MANAGER, is_active=False
        )
        self.assertIsNotNone(get_membership(self.user, self.business_a))
        self.assertIsNone(get_active_membership(self.user, self.business_a))
        self.assertFalse(is_active_member(self.user, self.business_a))
        self.assertFalse(has_business_permission(self.user, self.business_a, PERM_VIEW_BUSINESS))

    def test_role_permission_matrix(self):
        owner = BusinessMembership.objects.create(user=self.user, business=self.business_a, role=ROLE_OWNER)
        manager_user = get_user_model().objects.create_user(username="mgr", password="StrongPass!2345")
        staff_user = get_user_model().objects.create_user(username="stf", password="StrongPass!2345")
        BusinessMembership.objects.create(user=manager_user, business=self.business_a, role=ROLE_MANAGER)
        BusinessMembership.objects.create(user=staff_user, business=self.business_a, role=ROLE_STAFF)

        self.assertTrue(has_business_permission(self.user, self.business_a, PERM_EDIT_BUSINESS))
        self.assertTrue(has_business_permission(self.user, self.business_a, PERM_MANAGE_MEMBERSHIPS))
        self.assertTrue(has_business_permission(self.user, self.business_a, PERM_MANAGE_BUSINESS_SETTINGS))

        self.assertTrue(has_business_permission(manager_user, self.business_a, PERM_MANAGE_SERVICES))
        self.assertFalse(has_business_permission(manager_user, self.business_a, PERM_EDIT_BUSINESS))
        self.assertFalse(has_business_permission(manager_user, self.business_a, PERM_MANAGE_MEMBERSHIPS))
        self.assertFalse(has_business_permission(manager_user, self.business_a, PERM_MANAGE_BUSINESS_SETTINGS))
        self.assertTrue(has_business_permission(manager_user, self.business_a, PERM_VIEW_OPERATIONAL_INFO))

        self.assertTrue(has_business_permission(staff_user, self.business_a, PERM_VIEW_BUSINESS))
        self.assertTrue(has_business_permission(staff_user, self.business_a, PERM_ACCESS_QUEUE_OPERATIONS))
        self.assertTrue(has_business_permission(staff_user, self.business_a, PERM_VIEW_OPERATIONAL_INFO))
        self.assertFalse(has_business_permission(staff_user, self.business_a, PERM_MANAGE_SERVICES))
        self.assertFalse(has_business_permission(staff_user, self.business_a, PERM_EDIT_BUSINESS))
        self.assertFalse(has_business_permission(staff_user, self.business_a, PERM_MANAGE_MEMBERSHIPS))
        self.assertFalse(has_business_permission(staff_user, self.business_a, PERM_MANAGE_BUSINESS_SETTINGS))
        self.assertTrue(owner.is_active)

    def test_decorator_redirects_anonymous_user(self):
        url = reverse("test-owner-only", kwargs={"slug": self.business_a.slug})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 302)
        self.assertIn("/accounts/login/?next=", response.url)

    def test_decorator_returns_404_for_non_member_active_business(self):
        self.client.force_login(self.other_user)
        url = reverse("test-owner-only", kwargs={"slug": self.business_a.slug})
        response = self.client.get(url)
        self.assertEqual(response.status_code, 404)

    def test_decorator_returns_404_for_inactive_member(self):
        BusinessMembership.objects.create(
            user=self.user, business=self.business_a, role=ROLE_OWNER, is_active=False
        )
        self.client.force_login(self.user)
        response = self.client.get(reverse("test-owner-only", kwargs={"slug": self.business_a.slug}))
        self.assertEqual(response.status_code, 404)

    def test_role_decorator_denies_insufficient_role_with_403(self):
        BusinessMembership.objects.create(user=self.user, business=self.business_a, role=ROLE_STAFF)
        self.client.force_login(self.user)
        response = self.client.get(reverse("test-owner-only", kwargs={"slug": self.business_a.slug}))
        self.assertEqual(response.status_code, 403)

    def test_permission_decorator_allows_manager_denies_staff(self):
        manager = get_user_model().objects.create_user(username="mgr2", password="StrongPass!2345")
        BusinessMembership.objects.create(user=manager, business=self.business_a, role=ROLE_MANAGER)
        self.client.force_login(manager)
        ok = self.client.get(reverse("test-manage-services", kwargs={"slug": self.business_a.slug}))
        self.assertEqual(ok.status_code, 200)
        self.assertContains(ok, "services:MANAGER")

        BusinessMembership.objects.create(user=self.user, business=self.business_a, role=ROLE_STAFF)
        self.client.force_login(self.user)
        denied = self.client.get(reverse("test-manage-services", kwargs={"slug": self.business_a.slug}))
        self.assertEqual(denied.status_code, 403)

    def test_manager_denied_owner_only_permission(self):
        BusinessMembership.objects.create(user=self.user, business=self.business_a, role=ROLE_MANAGER)
        self.client.force_login(self.user)
        response = self.client.get(reverse("test-manage-settings", kwargs={"slug": self.business_a.slug}))
        self.assertEqual(response.status_code, 403)

    def test_multi_business_isolation(self):
        # Same user: OWNER in A, STAFF in B.
        BusinessMembership.objects.create(user=self.user, business=self.business_a, role=ROLE_OWNER)
        BusinessMembership.objects.create(user=self.user, business=self.business_b, role=ROLE_STAFF)
        self.client.force_login(self.user)

        self.assertEqual(self.client.get(reverse("test-owner-only", kwargs={"slug": self.business_a.slug})).status_code, 200)
        self.assertEqual(self.client.get(reverse("test-manage-settings", kwargs={"slug": self.business_a.slug})).status_code, 200)

        # In business B this same user is only STAFF.
        self.assertEqual(self.client.get(reverse("test-owner-only", kwargs={"slug": self.business_b.slug})).status_code, 403)
        self.assertEqual(self.client.get(reverse("test-manage-settings", kwargs={"slug": self.business_b.slug})).status_code, 403)
        # But staff-level permission still works in B.
        self.assertEqual(self.client.get(reverse("test-manage-services", kwargs={"slug": self.business_b.slug})).status_code, 403)  # staff cannot manage services
        # View access permission is granted by role matrix; check helper directly.
        self.assertTrue(has_business_permission(self.user, self.business_b, PERM_VIEW_BUSINESS))
        self.assertFalse(has_business_permission(self.user, self.business_b, PERM_EDIT_BUSINESS))

    def test_membership_from_other_business_does_not_grant_access(self):
        BusinessMembership.objects.create(user=self.user, business=self.business_a, role=ROLE_OWNER)
        # No membership in business_b.
        self.client.force_login(self.user)
        response = self.client.get(reverse("test-owner-only", kwargs={"slug": self.business_b.slug}))
        self.assertEqual(response.status_code, 404)


class BusinessDetailRBACTests(TestCase):
    def setUp(self):
        self.owner = get_user_model().objects.create_user(username="owner", password="StrongPass!2345")
        self.manager = get_user_model().objects.create_user(username="manager", password="StrongPass!2345")
        self.staff = get_user_model().objects.create_user(username="staff", password="StrongPass!2345")
        self.outsider = get_user_model().objects.create_user(username="outsider", password="StrongPass!2345")
        self.business = Business.objects.create(name="Clinic", business_type="Dental", phone="9999999999")
        BusinessMembership.objects.create(user=self.owner, business=self.business, role=ROLE_OWNER)
        BusinessMembership.objects.create(user=self.manager, business=self.business, role=ROLE_MANAGER)
        BusinessMembership.objects.create(user=self.staff, business=self.business, role=ROLE_STAFF)

    def test_active_members_can_view_business(self):
        for user, expected_role in [(self.owner, "Owner"), (self.manager, "Manager"), (self.staff, "Staff")]:
            self.client.force_login(user)
            response = self.client.get(reverse("businesses:detail", kwargs={"slug": self.business.slug}))
            self.assertEqual(response.status_code, 200)
            self.assertContains(response, "Clinic")
            self.assertContains(response, expected_role)

    def test_non_member_gets_404(self):
        self.client.force_login(self.outsider)
        response = self.client.get(reverse("businesses:detail", kwargs={"slug": self.business.slug}))
        self.assertEqual(response.status_code, 404)

    def test_inactive_member_gets_404(self):
        inactive = get_user_model().objects.create_user(username="inactive", password="StrongPass!2345")
        BusinessMembership.objects.create(user=inactive, business=self.business, role=ROLE_STAFF, is_active=False)
        self.client.force_login(inactive)
        response = self.client.get(reverse("businesses:detail", kwargs={"slug": self.business.slug}))
        self.assertEqual(response.status_code, 404)

    def test_anonymous_redirected_to_login(self):
        url = reverse("businesses:detail", kwargs={"slug": self.business.slug})
        response = self.client.get(url)
        self.assertRedirects(response, f"/accounts/login/?next={url}")

    def test_business_registration_still_accessible_without_membership(self):
        self.client.force_login(self.outsider)
        response = self.client.get(reverse("businesses:register"))
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, "Register a business")
