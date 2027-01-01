from django.contrib import messages
from django.core.exceptions import PermissionDenied
from django.db import IntegrityError, transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.views.decorators.http import require_POST

from businesses.permissions import (
    PERM_ACCESS_QUEUE_OPERATIONS,
    PERM_MANAGE_SESSIONS,
    PERM_VIEW_SESSIONS,
    business_permission_required,
    has_business_permission,
)

from .forms import QueueSessionCreateForm, SessionDateFilterForm, WalkInRegistrationForm
from .models import QueueSession, QueueTicket
from .queue_metrics import build_session_queue_metrics
from .services import (
    QueueOperationError,
    call_next_ticket,
    cancel_ticket,
    complete_ticket,
    skip_ticket,
)
from .utils import (
    WalkInRegistrationError,
    format_token_display,
    get_business_local_date,
    register_walk_in,
)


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
    tickets = list(
        session.tickets.select_related("customer").order_by("token_number", "pk")
    )
    for ticket in tickets:
        ticket.display_token = format_token_display(session.service, ticket.token_number)

    metrics = build_session_queue_metrics(session, tickets=tickets)
    serving_ticket = metrics["serving_ticket"]
    waiting_entries = metrics["waiting_entries"]
    waiting_tickets = [entry["ticket"] for entry in waiting_entries]
    can_queue_operations = has_business_permission(
        request.user, business, PERM_ACCESS_QUEUE_OPERATIONS
    )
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
            "can_queue_operations": can_queue_operations,
            "can_register_walk_in": (
                can_queue_operations
                and session.status == "OPEN"
                and (
                    session.max_tokens is None
                    or session.last_token_number < session.max_tokens
                )
            ),
            "serving_ticket": serving_ticket,
            "waiting_tickets": waiting_tickets,
            "waiting_entries": waiting_entries,
            "average_service_minutes": metrics["average_minutes"],
            "serving_elapsed_minutes": metrics["serving_elapsed_minutes"],
            "serving_called_local_text": metrics["serving_called_local_text"],
            "completed_count": sum(1 for t in tickets if t.status == "COMPLETED"),
            "skipped_count": sum(1 for t in tickets if t.status == "SKIPPED"),
            "cancelled_count": sum(1 for t in tickets if t.status == "CANCELLED"),
            "total_issued_tokens": session.last_token_number,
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


@business_permission_required(PERM_ACCESS_QUEUE_OPERATIONS)
def walk_in_register(request, slug, session_id):
    business = request.business
    session = _get_tenant_session(business, session_id)

    is_open = session.status == "OPEN"
    is_full = (
        session.max_tokens is not None
        and session.last_token_number >= session.max_tokens
    )
    error = None
    if not is_open:
        error = f"This session is {session.get_status_display().lower()}; tokens cannot be generated."
    elif is_full:
        error = "This session has reached its maximum token limit."

    form = WalkInRegistrationForm(request.POST or None) if error is None else None
    if request.method == "POST" and error is None and form.is_valid():
        try:
            ticket, _customer, session = register_walk_in(
                business=business,
                session=session,
                name=form.cleaned_data["name"],
                phone=form.cleaned_data["phone"],
                created_by=request.user,
            )
        except WalkInRegistrationError as exc:
            error = str(exc)
        else:
            token_display = format_token_display(session.service, ticket.token_number)
            messages.success(
                request,
                f"Token {token_display} was issued for {session.service.name} "
                f"({session.session_date.isoformat()}).",
            )
            return redirect(
                "businesses:session_detail",
                slug=business.slug,
                session_id=session.pk,
            )

    return render(
        request,
        "queue_management/walk_in_register.html",
        {
            "business": business,
            "membership": request.business_membership,
            "session": session,
            "form": form,
            "error": error,
            "can_register": error is None,
        },
    )


def _run_queue_operation(request, business, session_id, operation, *, ticket_id=None):
    """Validate tenant scope, call the service layer, and report the outcome."""
    session = _get_tenant_session(business, session_id)
    ticket = None
    if ticket_id is not None:
        ticket = get_object_or_404(
            QueueTicket.objects.select_related("session", "session__service"),
            pk=ticket_id,
            session=session,
            session__service__business=business,
        )

    try:
        if ticket is None:
            result = operation(session, request.user, business=business)
        else:
            result = operation(ticket, request.user, business=business)
    except QueueOperationError as exc:
        messages.error(request, str(exc))
    else:
        display = format_token_display(session.service, result.token_number)
        messages.success(request, f"Token {display} was {result.status.lower()}.")

    return redirect(
        "businesses:session_detail",
        slug=business.slug,
        session_id=session.pk,
    )


@business_permission_required(PERM_ACCESS_QUEUE_OPERATIONS)
@require_POST
def call_next_view(request, slug, session_id):
    return _run_queue_operation(
        request, request.business, session_id, call_next_ticket
    )


@business_permission_required(PERM_ACCESS_QUEUE_OPERATIONS)
@require_POST
def complete_view(request, slug, session_id, ticket_id):
    return _run_queue_operation(
        request, request.business, session_id, complete_ticket, ticket_id=ticket_id
    )


@business_permission_required(PERM_ACCESS_QUEUE_OPERATIONS)
@require_POST
def skip_view(request, slug, session_id, ticket_id):
    return _run_queue_operation(
        request, request.business, session_id, skip_ticket, ticket_id=ticket_id
    )


@business_permission_required(PERM_ACCESS_QUEUE_OPERATIONS)
@require_POST
def cancel_view(request, slug, session_id, ticket_id):
    return _run_queue_operation(
        request, request.business, session_id, cancel_ticket, ticket_id=ticket_id
    )
