from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render

from .forms import BusinessRegistrationForm
from .models import Business, BusinessMembership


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


@login_required
def business_detail(request, slug):
    # Minimal tenant-safe confirmation page for Part 04:
    # only active members of this business can view it.
    membership = get_object_or_404(
        BusinessMembership.objects.select_related("business"),
        business__slug=slug,
        user=request.user,
        is_active=True,
    )
    return render(
        request,
        "businesses/detail.html",
        {"business": membership.business, "membership": membership},
    )
