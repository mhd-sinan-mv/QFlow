from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from businesses.permissions import (
    PERM_MANAGE_SESSIONS,
    PERM_VIEW_SESSIONS,
    business_permission_required,
    has_business_permission,
)

from .forms import QueueSessionCreateForm, SessionDateFilterForm
from .models import QueueSession
from .utils import get_business_local_date


def _get_tenant_session(business, session_id, *, lock=False):
    """Fetch a session only if its service belongs to the URL's business."""
    queryset = QueueSession.objects.select_related("service", "service__business")
    if lock:
        queryset = queryset.select_for_update(of=("self",))
    return get_object_or_404(queryset, pk=session_id, service__business=business)


@business_permission_required(PERM_VIEW_SESSIONS)
def session_list(request, slug):
    business = request.business
    sessions = (
        QueueSession.objects.filter(service__business=business)
        .select_related("service")
        .order_by("-session_date", "service__name", "pk")
    )

    filter_form = SessionDateFilterForm(request.GET or None)
    selected_date = None
    if filter_form.is_valid():
        selected_date = filter_form.cleaned_data.get("date")
        if selected_date is not None:
            sessions = sessions.filter(session_date=selected_date)

    return render(
        request,
        "queue_management/session_list.html",
        {
            "business": business,
            "membership": request.business_membership,
            "sessions": sessions,
            "filter_form": filter_form,
            "selected_date": selected_date,
            "today": get_business_local_date(business),
            "can_manage_sessions": has_business_permission(
                request.user, business, PERM_MANAGE_SESSIONS
            ),
        },
    )


@business_permission_required(PERM_MANAGE_SESSIONS)
def session_create(request, slug):
    business = request.business
    today = get_business_local_date(business)
    if request.method == "POST":
        form = QueueSessionCreateForm(request.POST, business=business)
        if form.is_valid():
            service = form.cleaned_data["service"]
            if service.business_id != business.pk or not service.is_active:
                raise PermissionDenied("Service is not available for this business.")
            try:
                with transaction.atomic():
                    session = QueueSession.objects.create(
                        service=service,
                        session_date=today,
                        status="OPEN",
                        last_token_number=0,
                        max_tokens=form.cleaned_data.get("max_tokens"),
                    )
            except IntegrityError:
                form.add_error(
                    "service",
                    "A session already exists for this service on "
                    f"{today.isoformat()} (business-local date).",
                )
            else:
                messages.success(
                    request,
                    f'Session for "{service.name}" on {today.isoformat()} was opened.',
                )
                return redirect(
                    "businesses:session_detail",
                    slug=business.slug,
                    session_id=session.pk,
                )
    else:
        form = QueueSessionCreateForm(business=business)

    return render(
        request,
        "queue_management/session_form.html",
        {
            "business": business,
            "membership": request.business_membership,
            "form": form,
            "today": today,
        },
    )


@business_permission_required(PERM_VIEW_SESSIONS)
def session_detail(request, slug, session_id):
    business = request.business
    session = _get_tenant_session(business, session_id)
    return render(
        request,
        "queue_management/session_detail.html",
        {
            "business": business,
            "membership": request.business_membership,
            "session": session,
            "today": get_business_local_date(business),
            "can_manage_sessions": has_business_permission(
                request.user, business, PERM_MANAGE_SESSIONS
            ),
        },
    )


def _change_session_status(request, business, session_id, allowed_from, new_status, message):
    """Atomically apply a server-side status transition with a conditional update."""
    with transaction.atomic():
        session = _get_tenant_session(business, session_id, lock=True)
        if session.status not in allowed_from:
            raise PermissionDenied("That session status change is not allowed.")

        updated = QueueSession.objects.filter(
            pk=session.pk,
            service_id=session.service_id,
            status=session.status,
        ).update(status=new_status)
        if updated != 1:
            raise PermissionDenied("Session status changed; please reload and try again.")

    messages.success(request, message)
    return redirect(
        "businesses:session_detail",
        slug=business.slug,
        session_id=session.pk,
    )


@business_permission_required(PERM_MANAGE_SESSIONS)
@require_POST
def session_pause(request, slug, session_id):
    return _change_session_status(
        request,
        request.business,
        session_id,
        allowed_from=("OPEN",),
        new_status="PAUSED",
        message="Session paused.",
    )


@business_permission_required(PERM_MANAGE_SESSIONS)
@require_POST
def session_resume(request, slug, session_id):
    return _change_session_status(
        request,
        request.business,
        session_id,
        allowed_from=("PAUSED",),
        new_status="OPEN",
        message="Session resumed.",
    )


@business_permission_required(PERM_MANAGE_SESSIONS)
@require_POST
def session_close(request, slug, session_id):
    return _change_session_status(
        request,
        request.business,
        session_id,
        allowed_from=("OPEN", "PAUSED"),
        new_status="CLOSED",
        message="Session closed.",
    )
