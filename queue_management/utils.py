"""Business-local date and walk-in token helpers."""

from datetime import datetime, timezone as dt_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.db import IntegrityError, OperationalError, transaction
from django.utils import timezone

from businesses.utils import DEFAULT_BUSINESS_TIME_ZONE

from .models import Customer, QueueSession, QueueTicket


def get_business_timezone(business):
    """Return the ZoneInfo configured for a business.

    Falls back to the default time zone if a stored value is corrupt, so
    business-local date calculations never crash on legacy/unvalidated data.
    """
    tz_name = getattr(business, "time_zone", None) or DEFAULT_BUSINESS_TIME_ZONE
    try:
        return ZoneInfo(tz_name)
    except (ZoneInfoNotFoundError, ValueError, KeyError):
        return ZoneInfo(DEFAULT_BUSINESS_TIME_ZONE)


def get_business_local_date(business, at=None):
    """Return the current date in the business's own time zone.

    ``at`` defaults to the current UTC-aware Django time and may be supplied
    for deterministic testing. Naive datetimes are treated as UTC.
    """
    moment = at if at is not None else timezone.now()
    if moment.tzinfo is None:
        moment = moment.replace(tzinfo=dt_timezone.utc)
    return moment.astimezone(get_business_timezone(business)).date()


TOKEN_NUMBER_WIDTH = 3
DEFAULT_TOKEN_PREFIX = "GEN"


def format_token_display(service, token_number):
    """Format a display token like DENT-001 from a numeric token number."""
    prefix = (getattr(service, "token_prefix", "") or "").strip().upper() or DEFAULT_TOKEN_PREFIX
    return f"{prefix}-{int(token_number):0{TOKEN_NUMBER_WIDTH}d}"


class WalkInRegistrationError(Exception):
    """Raised when a walk-in cannot be registered (session state, limits, etc.)."""


def register_walk_in(*, business, session, name, phone, created_by):
    """Create/reuse a business customer and issue a WAITING ticket atomically.

    Token numbering is server-side and uses QueueSession.last_token_number as the
    per-session counter. The counter increment and ticket row are committed in the
    same transaction so a failed insert cannot advance the counter.
    """
    if session.service.business_id != business.pk:
        raise WalkInRegistrationError("Session does not belong to this business.")
    if created_by is None or not getattr(created_by, "is_authenticated", False):
        raise WalkInRegistrationError("An authenticated staff user is required.")

    for attempt in range(2):
        try:
            with transaction.atomic():
                try:
                    locked_session = (
                        QueueSession.objects.select_for_update(of=("self",))
                        .select_related("service", "service__business")
                        .get(pk=session.pk, service__business=business)
                    )
                except QueueSession.DoesNotExist as exc:
                    raise WalkInRegistrationError("Session not found for this business.") from exc
                if locked_session.status != "OPEN":
                    raise WalkInRegistrationError(
                        "Tokens can only be generated for an open session."
                    )

                next_number = locked_session.last_token_number + 1
                if (
                    locked_session.max_tokens is not None
                    and next_number > locked_session.max_tokens
                ):
                    raise WalkInRegistrationError(
                        "This session has reached its maximum token limit."
                    )

                customer = (
                    Customer.objects.filter(business=business, phone=phone)
                    .order_by("pk")
                    .first()
                )
                if customer is None:
                    try:
                        # Savepoint keeps the outer transaction usable on PostgreSQL
                        # if a concurrent request inserted the same phone first.
                        with transaction.atomic():
                            customer = Customer.objects.create(
                                business=business,
                                name=name,
                                phone=phone,
                            )
                    except IntegrityError:
                        customer = (
                            Customer.objects.filter(business=business, phone=phone)
                            .order_by("pk")
                            .first()
                        )
                        if customer is None:
                            raise

                updated = QueueSession.objects.filter(
                    pk=locked_session.pk,
                    service_id=locked_session.service_id,
                    status="OPEN",
                    last_token_number=locked_session.last_token_number,
                ).update(last_token_number=next_number)
                if updated != 1:
                    raise WalkInRegistrationError(
                        "Session changed while issuing the token. Please try again."
                    )

                ticket = QueueTicket.objects.create(
                    session_id=locked_session.pk,
                    customer=customer,
                    created_by=created_by,
                    token_number=next_number,
                    status="WAITING",
                )
                locked_session.last_token_number = next_number
                return ticket, customer, locked_session
        except IntegrityError:
            # Rare race (e.g. duplicate token/customer row). Retry once; the
            # transaction rollback ensures last_token_number was not advanced.
            if attempt == 0:
                continue
            raise WalkInRegistrationError(
                "Could not issue a token due to a concurrent update. Please try again."
            )
        except OperationalError as exc:
            # SQLite raises this under write-lock contention (no row-level locks).
            raise WalkInRegistrationError(
                "The queue is busy right now. Please try again."
            ) from exc
