from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.shortcuts import redirect, render

from .forms import BusinessRegistrationForm
from .models import BusinessMembership
from .permissions import PERM_VIEW_BUSINESS, business_permission_required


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
