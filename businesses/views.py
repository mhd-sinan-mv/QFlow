from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import PermissionDenied, ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import (
    AddStaffMemberForm,
    BusinessRegistrationForm,
    BusinessSettingsForm,
    MemberRoleForm,
    ServiceForm,
)
from .models import BusinessMembership, Service
from .permissions import (
    PERM_ADD_STAFF_MEMBERS,
    PERM_EDIT_BUSINESS,
    PERM_MANAGE_MEMBER_ROLES,
    PERM_MANAGE_MEMBER_STATUS,
    PERM_MANAGE_SERVICES,
    PERM_VIEW_BUSINESS,
    PERM_VIEW_MEMBERSHIPS,
    ROLE_OWNER,
    ROLE_STAFF,
    business_permission_required,
    has_business_permission,
)


@login_required
def register_business(request):
    if request.method == "POST":
        form = BusinessRegistrationForm(request.POST, request.FILES)
        if form.is_valid():
            try:
                with transaction.atomic():
                    business = form.save()
                    BusinessMembership.objects.create(
                        user=request.user,
                        business=business,
                        role="OWNER",
                        is_active=True,
                    )
            except IntegrityError:
                form.add_error(
                    None,
                    "This business could not be registered right now. Please review the details and try again.",
                )
            else:
                messages.success(request, f'"{business.name}" was registered successfully. You are the owner.')
                return redirect("businesses:detail", slug=business.slug)
    else:
        form = BusinessRegistrationForm()

    return render(request, "businesses/register.html", {"form": form})


@business_permission_required(PERM_VIEW_BUSINESS)
def business_detail(request, slug):
    # Minimal tenant-safe confirmation page.
    # Authorization is enforced by the RBAC decorator (active membership in this business).
    membership = request.business_membership
    return render(
        request,
        "businesses/detail.html",
        {
            "business": membership.business,
            "membership": membership,
            "can_view_memberships": has_business_permission(
                request.user, membership.business, PERM_VIEW_MEMBERSHIPS
            ),
            "can_edit_business": has_business_permission(
                request.user, membership.business, PERM_EDIT_BUSINESS
            ),
        },
    )


@business_permission_required(PERM_VIEW_BUSINESS)
def service_list(request, slug):
    business = request.business
    services = Service.objects.filter(business=business).order_by("name", "id")
    can_manage_services = has_business_permission(request.user, business, PERM_MANAGE_SERVICES)
    return render(
        request,
        "businesses/service_list.html",
        {
            "business": business,
            "membership": request.business_membership,
            "services": services,
            "can_manage_services": can_manage_services,
        },
    )


def _save_service_form(form, *, business):
    """Save a service form with server-side business assignment and safe error handling."""
    service = form.save(commit=False)
    service.business = business  # enforce server-side business assignment
    try:
        with transaction.atomic():
            service.full_clean()
            service.save()
    except ValidationError as exc:
        if hasattr(exc, "message_dict"):
            for field, errors in exc.message_dict.items():
                target = field if field in form.fields else None
                for error in errors:
                    form.add_error(target, error)
        else:
            for error in exc.messages:
                form.add_error(None, error)
        return None
    except IntegrityError:
        form.add_error(None, "Could not save service. Check for duplicate name or token prefix.")
        return None
    return service


@business_permission_required(PERM_MANAGE_SERVICES)
def service_create(request, slug):
    business = request.business
    if request.method == "POST":
        form = ServiceForm(request.POST, business=business)
        if form.is_valid():
            service = _save_service_form(form, business=business)
            if service is not None:
                messages.success(request, f'Service "{service.name}" was created.')
                return redirect("businesses:service_list", slug=business.slug)
    else:
        form = ServiceForm(business=business)
    return render(
        request,
        "businesses/service_form.html",
        {"business": business, "membership": request.business_membership, "form": form, "mode": "create"},
    )


@business_permission_required(PERM_MANAGE_SERVICES)
def service_edit(request, slug, service_id):
    business = request.business
    service = get_object_or_404(Service, pk=service_id, business=business)
    if request.method == "POST":
        form = ServiceForm(request.POST, instance=service, business=business)
        if form.is_valid():
            updated = _save_service_form(form, business=business)
            if updated is not None:
                messages.success(request, f'Service "{updated.name}" was updated.')
                return redirect("businesses:service_list", slug=business.slug)
    else:
        form = ServiceForm(instance=service, business=business)
    return render(
        request,
        "businesses/service_form.html",
        {
            "business": business,
            "membership": request.business_membership,
            "form": form,
            "service": service,
            "mode": "edit",
        },
    )


@business_permission_required(PERM_MANAGE_SERVICES)
@require_POST
def service_toggle_status(request, slug, service_id):
    business = request.business
    service = get_object_or_404(Service, pk=service_id, business=business)
    service.is_active = not service.is_active
    service.save(update_fields=["is_active"])
    if service.is_active:
        messages.success(request, f'Service "{service.name}" was activated.')
    else:
        messages.success(request, f'Service "{service.name}" was deactivated.')
    return redirect("businesses:service_list", slug=business.slug)


def _assert_active_owner_exists(business):
    """Guard against leaving a business without an active OWNER.

    Called inside an atomic block so a failed guard rolls back the change.
    """
    if not BusinessMembership.objects.filter(
        business=business, role=ROLE_OWNER, is_active=True
    ).exists():
        raise PermissionDenied("A business must retain at least one active owner.")


@business_permission_required(PERM_VIEW_MEMBERSHIPS)
def member_list(request, slug):
    business = request.business
    members = (
        BusinessMembership.objects.filter(business=business)
        .select_related("user")
        .order_by("role", "user__username", "pk")
    )
    return render(
        request,
        "businesses/member_list.html",
        {
            "business": business,
            "membership": request.business_membership,
            "members": members,
            "can_add_staff": has_business_permission(request.user, business, PERM_ADD_STAFF_MEMBERS),
            "can_manage_roles": has_business_permission(request.user, business, PERM_MANAGE_MEMBER_ROLES),
            "can_manage_status": has_business_permission(request.user, business, PERM_MANAGE_MEMBER_STATUS),
        },
    )


@business_permission_required(PERM_ADD_STAFF_MEMBERS)
def member_add(request, slug):
    business = request.business
    if request.method == "POST":
        form = AddStaffMemberForm(request.POST, business=business)
        if form.is_valid():
            try:
                with transaction.atomic():
                    BusinessMembership.objects.create(
                        user=form.selected_user,
                        business=business,
                        role=ROLE_STAFF,
                        is_active=True,
                    )
            except IntegrityError:
                form.add_error(None, "That user is already a member of this business.")
            else:
                messages.success(
                    request,
                    f'"{form.selected_user.username}" was added as STAFF to "{business.name}".',
                )
                return redirect("businesses:member_list", slug=business.slug)
    else:
        form = AddStaffMemberForm(business=business)
    return render(
        request,
        "businesses/member_add.html",
        {"business": business, "membership": request.business_membership, "form": form},
    )


@business_permission_required(PERM_MANAGE_MEMBER_ROLES)
@require_POST
def member_change_role(request, slug, membership_id):
    business = request.business
    with transaction.atomic():
        membership = get_object_or_404(
            BusinessMembership.objects.select_for_update(),
            pk=membership_id,
            business=business,
        )
        form = MemberRoleForm(
            request.POST, membership=membership, acting_user=request.user
        )
        if not form.is_valid():
            raise PermissionDenied("You do not have permission to make that role change.")

        updated = BusinessMembership.objects.filter(
            pk=membership.pk,
            business=business,
            role=membership.role,
        ).update(role=form.cleaned_data["role"])
        if updated != 1:
            raise PermissionDenied("Membership changed; please reload and try again.")

        _assert_active_owner_exists(business)

    messages.success(
        request,
        f'"{membership.user.username}" is now {form.cleaned_data["role"]}.',
    )
    return redirect("businesses:member_list", slug=business.slug)


@business_permission_required(PERM_MANAGE_MEMBER_STATUS)
@require_POST
def member_toggle_status(request, slug, membership_id):
    business = request.business
    with transaction.atomic():
        membership = get_object_or_404(
            BusinessMembership.objects.select_for_update(),
            pk=membership_id,
            business=business,
        )
        if membership.role == ROLE_OWNER:
            raise PermissionDenied("An owner's membership cannot be deactivated here.")
        if membership.user_id == request.user.pk:
            raise PermissionDenied("You cannot change your own membership status.")

        new_status = not membership.is_active
        updated = BusinessMembership.objects.filter(
            pk=membership.pk,
            business=business,
            is_active=membership.is_active,
        ).update(is_active=new_status)
        if updated != 1:
            raise PermissionDenied("Membership changed; please reload and try again.")

        _assert_active_owner_exists(business)

    if new_status:
        messages.success(request, f'"{membership.user.username}" was reactivated.')
    else:
        messages.success(request, f'"{membership.user.username}" was deactivated.')
    return redirect("businesses:member_list", slug=business.slug)


@business_permission_required(PERM_EDIT_BUSINESS)
def business_settings(request, slug):
    business = request.business
    if request.method == "POST":
        form = BusinessSettingsForm(request.POST, request.FILES, instance=business)
        if form.is_valid():
            try:
                with transaction.atomic():
                    updated = form.save()
            except ValidationError as exc:
                if hasattr(exc, "message_dict"):
                    for field, errors in exc.message_dict.items():
                        target = field if field in form.fields else None
                        for error in errors:
                            form.add_error(target, error)
                else:
                    for error in exc.messages:
                        form.add_error(None, error)
            except IntegrityError:
                form.add_error(None, "Business settings could not be saved. Please try again.")
            else:
                messages.success(request, "Business settings updated.")
                return redirect("businesses:business_settings", slug=updated.slug)
    else:
        form = BusinessSettingsForm(instance=business)
    return render(
        request,
        "businesses/business_settings.html",
        {"business": business, "membership": request.business_membership, "form": form},
    )
