"""Reusable business logic for queue ticket state transitions.

Views handle HTTP/permissions; this module enforces session and ticket state,
scoping, and database integrity inside atomic transactions.
"""

from django.db import IntegrityError, OperationalError, transaction
from django.utils import timezone

from .models import QueueSession, QueueTicket


class QueueOperationError(Exception):
    """Raised when a queue state transition is not permitted."""


def _lock_session(session_id, *, business=None):
    """Lock the session row where supported and verify tenant ownership."""
    queryset = QueueSession.objects.select_for_update(of=("self",))
    if business is not None:
        queryset = queryset.filter(service__business=business)
    try:
        return queryset.get(pk=session_id)
    except QueueSession.DoesNotExist as exc:
        raise QueueOperationError("Session not found for this business.") from exc


def _get_ticket_after_lock(ticket_id, session_id, *, business=None):
    """Re-read the ticket after acquiring the session lock."""
    queryset = QueueTicket.objects.select_related("session", "session__service", "customer")
    if business is not None:
        queryset = queryset.filter(session__service__business=business)
    try:
        return queryset.get(pk=ticket_id, session_id=session_id)
    except QueueTicket.DoesNotExist as exc:
        raise QueueOperationError("Ticket not found for this business.") from exc


def _transition_ticket(
    ticket,
    *,
    business=None,
    allowed_session_statuses,
    allowed_ticket_status,
    new_status,
    error_message,
    completed_at=False,
):
    """Apply a conditional ticket status update inside an atomic block."""
    try:
        with transaction.atomic():
            session = _lock_session(ticket.session_id, business=business)
            current = _get_ticket_after_lock(
                ticket.pk, session.pk, business=business
            )

            if session.status == "CLOSED" or session.status not in allowed_session_statuses:
                raise QueueOperationError(
                    "Queue operations are not allowed for a closed session."
                    if session.status == "CLOSED"
                    else f"Queue operations are not allowed while the session is {session.status.lower()}."
                )
            if current.status != allowed_ticket_status:
                raise QueueOperationError(error_message)

            updates = {"status": new_status}
            if completed_at:
                updates["completed_at"] = timezone.now()
            updated = QueueTicket.objects.filter(
                pk=current.pk,
                session_id=session.pk,
                status=allowed_ticket_status,
            ).update(**updates)
            if updated != 1:
                raise QueueOperationError(
                    "Ticket changed while processing. Please reload and try again."
                )

            current.status = new_status
            if completed_at:
                current.completed_at = updates["completed_at"]
            return current
    except OperationalError as exc:
        raise QueueOperationError("The queue is busy right now. Please try again.") from exc


def call_next_ticket(session, user=None, *, business=None):
    """Call the oldest WAITING ticket in an OPEN session to SERVING (FIFO)."""
    try:
        with transaction.atomic():
            locked_session = _lock_session(session.pk, business=business)
            if locked_session.status != "OPEN":
                raise QueueOperationError(
                    f"Tickets can only be called for an open session "
                    f"(current status: {locked_session.get_status_display().lower()})."
                )

            if QueueTicket.objects.filter(
                session_id=locked_session.pk, status="SERVING"
            ).exists():
                raise QueueOperationError(
                    "A customer is already being served. Complete or skip the "
                    "current customer before calling the next one."
                )

            waiting = (
                QueueTicket.objects.filter(
                    session_id=locked_session.pk, status="WAITING"
                )
                .order_by("token_number", "pk")
                .first()
            )
            if waiting is None:
                raise QueueOperationError("No waiting customers in this queue.")

            updated = QueueTicket.objects.filter(
                pk=waiting.pk,
                session_id=locked_session.pk,
                status="WAITING",
            ).update(status="SERVING", called_at=timezone.now())
            if updated != 1:
                raise QueueOperationError(
                    "Queue changed while calling the next customer. Please try again."
                )

            waiting.status = "SERVING"
            return waiting
    except IntegrityError as exc:
        raise QueueOperationError(
            "A customer is already being served. Complete or skip the current "
            "customer before calling the next one."
        ) from exc
    except OperationalError as exc:
        raise QueueOperationError("The queue is busy right now. Please try again.") from exc


def complete_ticket(ticket, user=None, *, business=None):
    """Complete the currently SERVING ticket (OPEN or PAUSED sessions only)."""
    return _transition_ticket(
        ticket,
        business=business,
        allowed_session_statuses=("OPEN", "PAUSED"),
        allowed_ticket_status="SERVING",
        new_status="COMPLETED",
        error_message="Only the currently serving ticket can be completed.",
        completed_at=True,
    )


def skip_ticket(ticket, user=None, *, business=None):
    """Skip the currently SERVING ticket (OPEN or PAUSED sessions only)."""
    return _transition_ticket(
        ticket,
        business=business,
        allowed_session_statuses=("OPEN", "PAUSED"),
        allowed_ticket_status="SERVING",
        new_status="SKIPPED",
        error_message="Only the currently serving ticket can be skipped.",
    )


def cancel_ticket(ticket, user=None, *, business=None):
    """Cancel a WAITING ticket (OPEN or PAUSED sessions only)."""
    return _transition_ticket(
        ticket,
        business=business,
        allowed_session_statuses=("OPEN", "PAUSED"),
        allowed_ticket_status="WAITING",
        new_status="CANCELLED",
        error_message="Only a waiting ticket can be cancelled.",
    )
