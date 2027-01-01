"""Centralized RBAC helpers for business-scoped authorization.

All checks are scoped to a specific Business. A user's role in one business
must never grant access to another business.
"""

from functools import wraps

from django.contrib.auth.views import redirect_to_login
from django.core.exceptions import PermissionDenied
from django.shortcuts import get_object_or_404

from .models import Business, BusinessMembership


# Roles (mirror BusinessMembership.ROLE_CHOICES; do not rename).
ROLE_OWNER = "OWNER"
ROLE_MANAGER = "MANAGER"
ROLE_STAFF = "STAFF"

ALL_ROLES = (ROLE_OWNER, ROLE_MANAGER, ROLE_STAFF)

# Permission names used by the application.
PERM_VIEW_BUSINESS = "view_business"
PERM_EDIT_BUSINESS = "edit_business"
PERM_MANAGE_MEMBERSHIPS = "manage_memberships"
PERM_VIEW_MEMBERSHIPS = "view_memberships"
PERM_ADD_STAFF_MEMBERS = "add_staff_members"
PERM_MANAGE_MEMBER_ROLES = "manage_member_roles"
PERM_MANAGE_MEMBER_STATUS = "manage_member_status"
PERM_MANAGE_SERVICES = "manage_services"
PERM_ACCESS_QUEUE_OPERATIONS = "access_queue_operations"
PERM_MANAGE_BUSINESS_SETTINGS = "manage_business_settings"
PERM_VIEW_OPERATIONAL_INFO = "view_operational_info"
PERM_VIEW_SESSIONS = "view_sessions"
PERM_MANAGE_SESSIONS = "manage_sessions"

# Initial permission matrix (Part 05 foundation).
ROLE_PERMISSIONS = {
    ROLE_OWNER: {
        PERM_VIEW_BUSINESS,
        PERM_EDIT_BUSINESS,
        PERM_MANAGE_MEMBERSHIPS,
        PERM_VIEW_MEMBERSHIPS,
        PERM_ADD_STAFF_MEMBERS,
        PERM_MANAGE_MEMBER_ROLES,
        PERM_MANAGE_MEMBER_STATUS,
        PERM_MANAGE_SERVICES,
        PERM_ACCESS_QUEUE_OPERATIONS,
        PERM_MANAGE_BUSINESS_SETTINGS,
        PERM_VIEW_OPERATIONAL_INFO,
        PERM_VIEW_SESSIONS,
        PERM_MANAGE_SESSIONS,
    },
    ROLE_MANAGER: {
        PERM_VIEW_BUSINESS,
        PERM_VIEW_MEMBERSHIPS,
        PERM_ADD_STAFF_MEMBERS,
        PERM_MANAGE_SERVICES,
        PERM_ACCESS_QUEUE_OPERATIONS,
        PERM_VIEW_OPERATIONAL_INFO,
        PERM_VIEW_SESSIONS,
        PERM_MANAGE_SESSIONS,
    },
    ROLE_STAFF: {
        PERM_VIEW_BUSINESS,
        PERM_ACCESS_QUEUE_OPERATIONS,
        PERM_VIEW_OPERATIONAL_INFO,
        PERM_VIEW_SESSIONS,
    },
}


def get_membership(user, business):
    """Return the user's membership for a business, or None.

    Scoped to the exact business. Inactive memberships are returned (callers can
    inspect is_active) but are never treated as authorized by the helpers below.
    """
    if not getattr(user, "is_authenticated", False) or business is None:
        return None
    business_id = getattr(business, "pk", business)
    return (
        BusinessMembership.objects.select_related("business", "user")
        .filter(user=user, business_id=business_id)
        .first()
    )


def get_active_membership(user, business):
    """Return active membership for this business, or None."""
    membership = get_membership(user, business)
    if membership is None or not membership.is_active:
        return None
    return membership


def is_active_member(user, business, roles=None):
    """True when user has an active membership in this business (optionally role-filtered)."""
    membership = get_active_membership(user, business)
    if membership is None:
        return False
    if roles is None:
        return True
    return membership.role in set(roles)


def has_business_permission(user, business, permission):
    """True when user has an active membership granting *permission* for this business."""
    membership = get_active_membership(user, business)
    if membership is None:
        return False
    return permission in ROLE_PERMISSIONS.get(membership.role, set())


def get_business_or_404(slug):
    return get_object_or_404(Business, slug=slug)


def _deny_no_active_membership():
    # 404 avoids leaking business existence/membership state.
    from django.http import Http404

    raise Http404("Business not found.")


def business_membership_required(view_func=None, *, slug_kwarg="slug", roles=None, permission=None):
    """Require an active business membership (and optional role/permission).

    - Anonymous -> login redirect.
    - No active membership for the target business (non-member/inactive/wrong business) -> 404.
    - Active member but insufficient role/permission -> 403.
    - Success -> attaches request.business and request.business_membership.
    """
    allowed_roles = None if roles is None else tuple(roles)

    def decorator(func):
        @wraps(func)
        def _wrapped(request, *args, **kwargs):
            if not request.user.is_authenticated:
                return redirect_to_login(request.get_full_path())

            slug = kwargs.get(slug_kwarg)
            business = get_business_or_404(slug)
            membership = get_active_membership(request.user, business)
            if membership is None:
                _deny_no_active_membership()

            if allowed_roles is not None and membership.role not in allowed_roles:
                raise PermissionDenied("You do not have permission to access this business resource.")

            if permission is not None and permission not in ROLE_PERMISSIONS.get(membership.role, set()):
                raise PermissionDenied("You do not have permission to access this business resource.")

            request.business = business
            request.business_membership = membership
            return func(request, *args, **kwargs)

        return _wrapped

    if view_func is not None:
        return decorator(view_func)
    return decorator


def business_role_required(*roles, slug_kwarg="slug"):
    """Require active membership with one of the given roles for the business."""
    if not roles:
        raise ValueError("business_role_required requires at least one role.")
    unknown = set(roles) - set(ALL_ROLES)
    if unknown:
        raise ValueError(f"Unknown role(s): {sorted(unknown)}")
    return business_membership_required(slug_kwarg=slug_kwarg, roles=roles)


def business_permission_required(permission, *, slug_kwarg="slug"):
    """Require active membership with a specific permission for the business."""
    known_permissions = set().union(*ROLE_PERMISSIONS.values())
    if permission not in known_permissions:
        raise ValueError(f"Unknown permission: {permission}")
    return business_membership_required(slug_kwarg=slug_kwarg, permission=permission)
