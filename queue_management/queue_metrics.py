"""Reusable queue-position and estimated-waiting-time calculations.

All calculations are scoped to a single session/service and use timezone-aware
datetimes. No calculation logic belongs in templates.
"""

import math
from datetime import timedelta
from datetime import timezone as dt_timezone

from django.db.models import DurationField, ExpressionWrapper, F, Subquery
from django.db.models.aggregates import Avg
from django.utils import timezone

from .models import QueueTicket
from .utils import get_business_timezone

# Bound the historical sample so old data does not dominate the average.
RECENT_COMPLETED_SAMPLE_LIMIT = 50
# Ignore implausible service observations (e.g. stale/bad timestamps).
MAX_VALID_SERVICE_MINUTES = 240
# Cap the estimated remaining time for the customer currently being served.
MAX_SERVING_REMAINING_MINUTES = 60


def _aware(moment):
    """Normalize a datetime to timezone-aware UTC; return None if invalid."""
    if moment is None:
        return None
    if moment.tzinfo is None:
        return moment.replace(tzinfo=dt_timezone.utc)
    return moment


def _fallback_duration_minutes(service):
    """Use the existing Service.estimated_duration field as the configured fallback."""
    estimate = getattr(service, "estimated_duration", None)
    if estimate is None:
        return None
    try:
        estimate = float(estimate)
    except (TypeError, ValueError):
        return None
    return estimate if estimate > 0 else None


def get_waiting_position(ticket, *, waiting_tickets=None):
    """Return the 1-based FIFO position of a WAITING ticket, or None otherwise.

    ``waiting_tickets`` may be supplied as an already-ordered iterable of the
    session's WAITING tickets to avoid an extra database query.
    """
    if ticket is None or ticket.status != "WAITING":
        return None

    if waiting_tickets is not None:
        position = 0
        for candidate in waiting_tickets:
            if candidate.status != "WAITING":
                continue
            position += 1
            if candidate.pk == ticket.pk:
                return position
            if (candidate.token_number, candidate.pk) > (ticket.token_number, ticket.pk):
                break
        return None

    return (
        QueueTicket.objects.filter(
            session_id=ticket.session_id,
            status="WAITING",
            token_number__lt=ticket.token_number,
        ).count()
        + 1
    )


def get_average_service_minutes(service, *, sample_limit=RECENT_COMPLETED_SAMPLE_LIMIT):
    """Average actual service duration in minutes for a service's recent completed tickets.

    Uses one bounded aggregate query over up to ``sample_limit`` most recent
    completed tickets with valid ``called_at``/``completed_at`` timestamps from
    the same service (and therefore the same business). Falls back to the
    existing ``Service.estimated_duration`` when no valid history exists, and
    returns None when neither source is available.
    """
    if service is None or getattr(service, "pk", None) is None:
        return None
    if sample_limit < 1:
        return None

    duration = ExpressionWrapper(
        F("completed_at") - F("called_at"), output_field=DurationField()
    )
    recent_valid_ids = (
        QueueTicket.objects.filter(
            session__service_id=service.pk,
            session__service__business_id=service.business_id,
            status="COMPLETED",
            called_at__isnull=False,
            completed_at__isnull=False,
            completed_at__gte=F("called_at"),
        )
        .annotate(duration=duration)
        .filter(
            duration__gt=timedelta(0),
            duration__lte=timedelta(minutes=MAX_VALID_SERVICE_MINUTES),
        )
        .order_by("-completed_at", "-pk")
        .values("pk")[:sample_limit]
    )
    result = QueueTicket.objects.filter(pk__in=Subquery(recent_valid_ids)).aggregate(
        average_duration=Avg(duration)
    )
    average = result["average_duration"]
    if average is not None and average.total_seconds() > 0:
        return average.total_seconds() / 60.0
    return _fallback_duration_minutes(service)


def get_serving_elapsed_minutes(serving_ticket, *, now=None):
    """Minutes elapsed since a SERVING ticket was called, or None if invalid."""
    if serving_ticket is None or serving_ticket.status != "SERVING":
        return None
    called_at = _aware(serving_ticket.called_at)
    current = _aware(now if now is not None else timezone.now())
    if called_at is None or current is None or current < called_at:
        return None
    return (current - called_at).total_seconds() / 60.0


def get_remaining_serving_minutes(
    serving_ticket, average_minutes, *, now=None, cap=MAX_SERVING_REMAINING_MINUTES
):
    """Estimated minutes remaining for the currently serving customer.

    Uses ``average_minutes - elapsed`` where ``called_at`` is valid; never
    returns a negative value and caps the result at a sensible maximum. When
    ``called_at`` is missing/invalid, conservatively uses the capped average.
    """
    if serving_ticket is None or average_minutes is None or average_minutes <= 0:
        return 0.0
    cap = min(average_minutes, cap)
    elapsed = get_serving_elapsed_minutes(serving_ticket, now=now)
    if elapsed is None:
        return cap
    return min(cap, max(0.0, average_minutes - elapsed))


def calculate_waiting_eta(
    waiting_ticket,
    *,
    position=None,
    average_minutes=None,
    serving_remaining_minutes=0.0,
):
    """Approximate minutes a WAITING ticket will wait, or None if unavailable.

    Accounts for the currently serving customer's remaining time plus the
    average service time for each WAITING ticket ahead. Returns None (unknown)
    for non-WAITING tickets or when no duration estimate is available.
    """
    if waiting_ticket is None or waiting_ticket.status != "WAITING":
        return None
    if average_minutes is None or average_minutes <= 0:
        return None
    if position is None:
        position = get_waiting_position(waiting_ticket)
    if position is None or position < 1:
        return None

    ahead = max(0, position - 1)
    total = (serving_remaining_minutes or 0.0) + ahead * average_minutes
    return int(math.ceil(max(0.0, total)))


def build_session_queue_metrics(session, *, tickets=None, now=None):
    """Compute position and ETA for all waiting tickets with minimal queries.

    ``tickets`` can be the already-fetched, token-ordered session tickets; the
    average duration is computed once per service and reused for every ticket.
    """
    if tickets is None:
        tickets = list(
            session.tickets.select_related("customer").order_by("token_number", "pk")
        )
    current = _aware(now if now is not None else timezone.now())
    serving_ticket = next((t for t in tickets if t.status == "SERVING"), None)
    waiting_tickets = [t for t in tickets if t.status == "WAITING"]

    average_minutes = get_average_service_minutes(session.service)
    serving_remaining = (
        get_remaining_serving_minutes(serving_ticket, average_minutes, now=current)
        if serving_ticket is not None and average_minutes is not None
        else None
    )
    serving_elapsed = get_serving_elapsed_minutes(serving_ticket, now=current)

    waiting_entries = []
    for position, ticket in enumerate(waiting_tickets, start=1):
        eta_minutes = (
            calculate_waiting_eta(
                ticket,
                position=position,
                average_minutes=average_minutes,
                serving_remaining_minutes=serving_remaining or 0.0,
            )
            if average_minutes is not None
            else None
        )
        waiting_entries.append(
            {"ticket": ticket, "position": position, "eta_minutes": eta_minutes}
        )

    called_local = (
        _aware(serving_ticket.called_at).astimezone(
            get_business_timezone(session.service.business)
        )
        if serving_elapsed is not None
        else None
    )

    return {
        "average_minutes": average_minutes,
        "serving_ticket": serving_ticket,
        "serving_elapsed_minutes": (
            int(math.floor(serving_elapsed)) if serving_elapsed is not None else None
        ),
        "serving_called_local": called_local,
        "serving_called_local_text": called_local.strftime("%H:%M %Z") if called_local else None,
        "waiting_entries": waiting_entries,
    }
