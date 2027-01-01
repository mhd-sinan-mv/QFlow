from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.core.exceptions import ValidationError
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from .forms import BusinessRegistrationForm, ServiceForm
from .models import BusinessMembership, Service
from .permissions import (
    PERM_MANAGE_SERVICES,
    PERM_VIEW_BUSINESS,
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
        {"business": membership.business, "membership": membership},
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
