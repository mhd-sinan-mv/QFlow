from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import Business, BusinessMembership
from .permissions import (
    PERM_ADD_STAFF_MEMBERS,
    PERM_MANAGE_MEMBER_ROLES,
    PERM_MANAGE_MEMBER_STATUS,
    PERM_VIEW_MEMBERSHIPS,
    has_business_permission,
)


class StaffManagementTests(TestCase):
    def setUp(self):
        self.user_model = get_user_model()
        self.owner = self.user_model.objects.create_user(
            username="owner_a", email="owner_a@example.com", password="StrongPass!2345"
        )
        self.manager = self.user_model.objects.create_user(
            username="manager_a", email="manager_a@example.com", password="StrongPass!2345"
        )
        self.staff = self.user_model.objects.create_user(
            username="staff_a", email="staff_a@example.com", password="StrongPass!2345"
        )
        self.candidate = self.user_model.objects.create_user(
            username="newcomer", email="newcomer@example.com", password="StrongPass!2345"
        )
        self.outsider = self.user_model.objects.create_user(
            username="outsider", email="outsider@example.com", password="StrongPass!2345"
        )

        self.business_a = Business.objects.create(name="Alpha", business_type="Clinic", phone="1111111111")
        self.business_b = Business.objects.create(name="Beta", business_type="Salon", phone="2222222222")

        self.owner_membership = BusinessMembership.objects.create(
            user=self.owner, business=self.business_a, role="OWNER", is_active=True
        )
        self.manager_membership = BusinessMembership.objects.create(
            user=self.manager, business=self.business_a, role="MANAGER", is_active=True
        )
        self.staff_membership = BusinessMembership.objects.create(
            user=self.staff, business=self.business_a, role="STAFF", is_active=True
        )
        # Multi-business roles: staff_a is OWNER in B, owner_a is STAFF in B.
        self.owner_b_membership = BusinessMembership.objects.create(
            user=self.staff, business=self.business_b, role="OWNER", is_active=True
        )
        self.staff_b_membership = BusinessMembership.objects.create(
            user=self.owner, business=self.business_b, role="STAFF", is_active=True
        )

    def url(self, name, business=None, **kwargs):
        kwargs.setdefault("slug", (business or self.business_a).slug)
        return reverse(f"businesses:{name}", kwargs=kwargs)

    # --- member list ---
    def test_owner_and_manager_can_view_member_list(self):
        for user in (self.owner, self.manager):
            self.client.force_login(user)
            resp = self.client.get(self.url("member_list"))
            self.assertEqual(resp.status_code, 200)
            self.assertContains(resp, "owner_a")
            self.assertContains(resp, "manager_a")
            self.assertContains(resp, "Owner")
            self.assertContains(resp, "Manager")
            self.assertContains(resp, "Staff")

        # Manager sees add action but not role/status actions.
        self.client.force_login(self.manager)
        resp = self.client.get(self.url("member_list"))
        self.assertContains(resp, self.url("member_add"))
        self.assertNotContains(resp, self.url("member_change_role", membership_id=self.staff_membership.pk))
        self.assertNotContains(resp, self.url("member_toggle_status", membership_id=self.staff_membership.pk))

    def test_staff_cannot_view_member_list(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url("member_list")).status_code, 403)

    def test_non_member_and_inactive_member_cannot_view_member_list(self):
        self.client.force_login(self.outsider)
        self.assertEqual(self.client.get(self.url("member_list")).status_code, 404)

        inactive = self.user_model.objects.create_user(username="inactive", password="StrongPass!2345")
        BusinessMembership.objects.create(user=inactive, business=self.business_a, role="STAFF", is_active=False)
        self.client.force_login(inactive)
        self.assertEqual(self.client.get(self.url("member_list")).status_code, 404)

    def test_anonymous_redirected_from_member_list(self):
        url = self.url("member_list")
        resp = self.client.get(url)
        self.assertRedirects(resp, f"/accounts/login/?next={url}")

    # --- add members ---
    def test_owner_can_add_existing_user_by_username(self):
        self.client.force_login(self.owner)
        resp = self.client.post(self.url("member_add"), {"identifier": "newcomer"})
        self.assertRedirects(resp, self.url("member_list"))
        membership = BusinessMembership.objects.get(user=self.candidate, business=self.business_a)
        self.assertEqual(membership.role, "STAFF")
        self.assertTrue(membership.is_active)
        self.assertEqual(self.user_model.objects.filter(username="newcomer").count(), 1)
        self.assertEqual(BusinessMembership.objects.count(), 6)  # 5 initial + 1 new

    def test_owner_can_add_existing_user_by_email_case_insensitive(self):
        self.client.force_login(self.owner)
        resp = self.client.post(self.url("member_add"), {"identifier": "NEWCOMER@EXAMPLE.COM"})
        self.assertRedirects(resp, self.url("member_list"))
        self.assertTrue(
            BusinessMembership.objects.filter(
                user=self.candidate, business=self.business_a, role="STAFF", is_active=True
            ).exists()
        )

    def test_manager_can_add_existing_user_as_staff(self):
        self.client.force_login(self.manager)
        resp = self.client.post(self.url("member_add"), {"identifier": "newcomer"})
        self.assertRedirects(resp, self.url("member_list"))
        membership = BusinessMembership.objects.get(user=self.candidate, business=self.business_a)
        self.assertEqual(membership.role, "STAFF")
        self.assertTrue(membership.is_active)

    def test_staff_cannot_add_members(self):
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url("member_add")).status_code, 403)
        resp = self.client.post(self.url("member_add"), {"identifier": "newcomer"})
        self.assertEqual(resp.status_code, 403)
        self.assertFalse(BusinessMembership.objects.filter(user=self.candidate, business=self.business_a).exists())

    def test_nonexistent_user_is_handled_without_creating_account(self):
        self.client.force_login(self.owner)
        resp = self.client.post(self.url("member_add"), {"identifier": "does_not_exist"})
        self.assertEqual(resp.status_code, 200)
        form = resp.context["form"]
        self.assertIn("identifier", form.errors)
        self.assertFalse(self.user_model.objects.filter(username="does_not_exist").exists())
        self.assertEqual(BusinessMembership.objects.count(), 5)

    def test_duplicate_membership_is_handled(self):
        self.client.force_login(self.owner)
        resp = self.client.post(self.url("member_add"), {"identifier": "staff_a"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context["form"].errors)
        self.assertEqual(
            BusinessMembership.objects.filter(user=self.staff, business=self.business_a).count(), 1
        )

    def test_duplicate_inactive_membership_is_handled(self):
        inactive_user = self.user_model.objects.create_user(username="former", password="StrongPass!2345")
        BusinessMembership.objects.create(
            user=inactive_user, business=self.business_a, role="STAFF", is_active=False
        )
        self.client.force_login(self.owner)
        resp = self.client.post(self.url("member_add"), {"identifier": "former"})
        self.assertEqual(resp.status_code, 200)
        self.assertTrue(resp.context["form"].errors)
        self.assertEqual(
            BusinessMembership.objects.filter(user=inactive_user, business=self.business_a).count(), 1
        )

    def test_submitted_role_and_business_cannot_escalate_membership(self):
        self.client.force_login(self.owner)
        self.client.post(
            self.url("member_add"),
            {
                "identifier": "newcomer",
                "role": "OWNER",
                "business": self.business_b.pk,
                "is_active": "on",
            },
        )
        membership = BusinessMembership.objects.get(user=self.candidate)
        self.assertEqual(membership.role, "STAFF")
        self.assertEqual(membership.business, self.business_a)
        self.assertTrue(membership.is_active)

    # --- role changes ---
    def test_owner_can_promote_staff_to_manager(self):
        self.client.force_login(self.owner)
        resp = self.client.post(
            self.url("member_change_role", membership_id=self.staff_membership.pk),
            {"role": "MANAGER"},
        )
        self.assertRedirects(resp, self.url("member_list"))
        self.staff_membership.refresh_from_db()
        self.assertEqual(self.staff_membership.role, "MANAGER")

    def test_owner_can_demote_manager_to_staff(self):
        self.client.force_login(self.owner)
        resp = self.client.post(
            self.url("member_change_role", membership_id=self.manager_membership.pk),
            {"role": "STAFF"},
        )
        self.assertRedirects(resp, self.url("member_list"))
        self.manager_membership.refresh_from_db()
        self.assertEqual(self.manager_membership.role, "STAFF")

    def test_manager_cannot_promote_staff(self):
        self.client.force_login(self.manager)
        resp = self.client.post(
            self.url("member_change_role", membership_id=self.staff_membership.pk),
            {"role": "MANAGER"},
        )
        self.assertEqual(resp.status_code, 403)
        self.staff_membership.refresh_from_db()
        self.assertEqual(self.staff_membership.role, "STAFF")

    def test_staff_cannot_change_roles(self):
        self.client.force_login(self.staff)
        resp = self.client.post(
            self.url("member_change_role", membership_id=self.manager_membership.pk),
            {"role": "STAFF"},
        )
        self.assertEqual(resp.status_code, 403)
        self.manager_membership.refresh_from_db()
        self.assertEqual(self.manager_membership.role, "MANAGER")

    def test_owner_cannot_change_own_role(self):
        self.client.force_login(self.owner)
        resp = self.client.post(
            self.url("member_change_role", membership_id=self.owner_membership.pk),
            {"role": "STAFF"},
        )
        self.assertEqual(resp.status_code, 403)
        self.owner_membership.refresh_from_db()
        self.assertEqual(self.owner_membership.role, "OWNER")
        self.assertEqual(
            BusinessMembership.objects.filter(business=self.business_a, role="OWNER", is_active=True).count(),
            1,
        )

    def test_owner_cannot_change_another_owners_role(self):
        second_owner = BusinessMembership.objects.create(
            user=self.outsider, business=self.business_a, role="OWNER", is_active=True
        )
        self.client.force_login(self.owner)
        resp = self.client.post(
            self.url("member_change_role", membership_id=second_owner.pk), {"role": "MANAGER"}
        )
        self.assertEqual(resp.status_code, 403)
        second_owner.refresh_from_db()
        self.assertEqual(second_owner.role, "OWNER")

    def test_owner_cannot_assign_owner_role_via_role_form(self):
        self.client.force_login(self.owner)
        resp = self.client.post(
            self.url("member_change_role", membership_id=self.staff_membership.pk), {"role": "OWNER"}
        )
        self.assertEqual(resp.status_code, 403)
        self.staff_membership.refresh_from_db()
        self.assertEqual(self.staff_membership.role, "STAFF")

    def test_get_cannot_change_role(self):
        self.client.force_login(self.owner)
        resp = self.client.get(
            self.url("member_change_role", membership_id=self.staff_membership.pk)
        )
        self.assertEqual(resp.status_code, 405)
        self.staff_membership.refresh_from_db()
        self.assertEqual(self.staff_membership.role, "STAFF")

    def test_cross_business_membership_id_cannot_be_modified(self):
        self.client.force_login(self.owner)  # OWNER in A, STAFF in B
        resp = self.client.post(
            self.url("member_change_role", membership_id=self.owner_b_membership.pk),
            {"role": "MANAGER"},
        )
        self.assertEqual(resp.status_code, 404)
        self.owner_b_membership.refresh_from_db()
        self.assertEqual(self.owner_b_membership.role, "OWNER")

    # --- activation / deactivation ---
    def test_owner_can_deactivate_and_reactivate_staff(self):
        self.client.force_login(self.owner)
        url = self.url("member_toggle_status", membership_id=self.staff_membership.pk)
        resp = self.client.post(url)
        self.assertRedirects(resp, self.url("member_list"))
        self.staff_membership.refresh_from_db()
        self.assertFalse(self.staff_membership.is_active)

        # Deactivated member immediately loses access to this business.
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url("detail")).status_code, 404)
        self.assertEqual(self.client.get(self.url("member_list")).status_code, 404)

        self.client.force_login(self.owner)
        resp = self.client.post(url)
        self.assertRedirects(resp, self.url("member_list"))
        self.staff_membership.refresh_from_db()
        self.assertTrue(self.staff_membership.is_active)

        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url("detail")).status_code, 200)

    def test_manager_cannot_deactivate_or_reactivate(self):
        self.client.force_login(self.manager)
        url = self.url("member_toggle_status", membership_id=self.staff_membership.pk)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.staff_membership.refresh_from_db()
        self.assertTrue(self.staff_membership.is_active)

        self.staff_membership.is_active = False
        self.staff_membership.save(update_fields=["is_active"])
        self.assertEqual(self.client.post(url).status_code, 403)
        self.staff_membership.refresh_from_db()
        self.assertFalse(self.staff_membership.is_active)

    def test_staff_cannot_toggle_status(self):
        self.client.force_login(self.staff)
        url = self.url("member_toggle_status", membership_id=self.manager_membership.pk)
        self.assertEqual(self.client.post(url).status_code, 403)
        self.manager_membership.refresh_from_db()
        self.assertTrue(self.manager_membership.is_active)

    def test_last_active_owner_cannot_be_deactivated(self):
        self.client.force_login(self.owner)
        url = self.url("member_toggle_status", membership_id=self.owner_membership.pk)
        resp = self.client.post(url)
        self.assertEqual(resp.status_code, 403)
        self.owner_membership.refresh_from_db()
        self.assertTrue(self.owner_membership.is_active)
        self.assertEqual(self.client.get(self.url("detail")).status_code, 200)

    def test_get_cannot_toggle_membership_status(self):
        self.client.force_login(self.owner)
        resp = self.client.get(self.url("member_toggle_status", membership_id=self.staff_membership.pk))
        self.assertEqual(resp.status_code, 405)
        self.staff_membership.refresh_from_db()
        self.assertTrue(self.staff_membership.is_active)

    def test_cross_business_membership_id_cannot_be_toggled(self):
        self.client.force_login(self.owner)
        resp = self.client.post(
            self.url("member_toggle_status", membership_id=self.owner_b_membership.pk)
        )
        self.assertEqual(resp.status_code, 404)
        self.owner_b_membership.refresh_from_db()
        self.assertTrue(self.owner_b_membership.is_active)

    def test_deactivated_membership_record_is_kept(self):
        self.client.force_login(self.owner)
        self.client.post(self.url("member_toggle_status", membership_id=self.staff_membership.pk))
        self.assertTrue(
            BusinessMembership.objects.filter(pk=self.staff_membership.pk, is_active=False).exists()
        )

    # --- multi-business isolation ---
    def test_permissions_are_business_specific(self):
        # owner is OWNER in A, STAFF in B.
        self.assertTrue(has_business_permission(self.owner, self.business_a, PERM_MANAGE_MEMBER_ROLES))
        self.assertTrue(has_business_permission(self.owner, self.business_a, PERM_MANAGE_MEMBER_STATUS))
        self.assertFalse(has_business_permission(self.owner, self.business_b, PERM_VIEW_MEMBERSHIPS))
        self.assertFalse(has_business_permission(self.owner, self.business_b, PERM_ADD_STAFF_MEMBERS))
        self.assertFalse(has_business_permission(self.owner, self.business_b, PERM_MANAGE_MEMBER_ROLES))
        self.assertFalse(has_business_permission(self.owner, self.business_b, PERM_MANAGE_MEMBER_STATUS))

        self.client.force_login(self.owner)
        self.assertEqual(self.client.get(self.url("member_list", business=self.business_a)).status_code, 200)
        self.assertEqual(self.client.get(self.url("member_list", business=self.business_b)).status_code, 403)
        self.assertEqual(
            self.client.post(
                self.url("member_toggle_status", business=self.business_b, membership_id=self.staff_b_membership.pk)
            ).status_code,
            403,
        )

        # staff is STAFF in A, OWNER in B.
        self.assertFalse(has_business_permission(self.staff, self.business_a, PERM_VIEW_MEMBERSHIPS))
        self.assertTrue(has_business_permission(self.staff, self.business_b, PERM_MANAGE_MEMBER_STATUS))
        self.client.force_login(self.staff)
        self.assertEqual(self.client.get(self.url("member_list", business=self.business_a)).status_code, 403)
        self.assertEqual(self.client.get(self.url("member_list", business=self.business_b)).status_code, 200)
        self.assertEqual(
            self.client.post(
                self.url("member_toggle_status", business=self.business_b, membership_id=self.owner_b_membership.pk)
            ).status_code,
            403,  # own OWNER membership cannot be deactivated
        )
        self.assertEqual(
            self.client.post(
                self.url("member_toggle_status", business=self.business_b, membership_id=self.staff_b_membership.pk)
            ).status_code,
            302,  # OWNER in B can deactivate a STAFF member of B
        )
