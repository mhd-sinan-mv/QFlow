"""Business-local date helpers based on Business.time_zone."""

from datetime import datetime, timezone as dt_timezone
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.utils import timezone

from businesses.utils import DEFAULT_BUSINESS_TIME_ZONE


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
