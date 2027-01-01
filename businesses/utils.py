"""Shared helpers for phone, timezone, and logo validation."""

import re
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from django.core.exceptions import ValidationError
from django.core.validators import RegexValidator

PHONE_MAX_LENGTH = 16

PHONE_VALIDATOR = RegexValidator(
    regex=r'^\+?\d{7,15}$',
    message='Enter a valid phone number with 7 to 15 digits, optionally starting with "+".',
    code='invalid_phone',
)

_PHONE_NOISE = re.compile(r'[\s\-().]')


def normalize_phone(value):
    """Strip common formatting characters while keeping an optional leading '+'."""
    if value is None:
        return value
    return _PHONE_NOISE.sub('', str(value))


class NormalizedPhoneMixin:
    """Normalize phone numbers for both form validation and ORM saves."""

    def clean_fields(self, exclude=None):
        if self.phone:
            self.phone = normalize_phone(self.phone)
        super().clean_fields(exclude=exclude)

    def save(self, *args, **kwargs):
        if self.phone:
            self.phone = normalize_phone(self.phone)
        super().save(*args, **kwargs)


IANA_TIME_ZONE_PATTERN = re.compile(r'^[A-Za-z0-9_+\-]+(?:/[A-Za-z0-9_+\-]+)*$')
DEFAULT_BUSINESS_TIME_ZONE = 'Asia/Kolkata'


def validate_iana_time_zone(value):
    """Validate an IANA timezone identifier using zoneinfo.ZoneInfo."""
    if not value or not isinstance(value, str) or not IANA_TIME_ZONE_PATTERN.fullmatch(value):
        raise ValidationError(
            'Enter a valid IANA timezone (e.g. Asia/Kolkata, Europe/London).',
            code='invalid_time_zone',
        )
    try:
        ZoneInfo(value)
    except (ZoneInfoNotFoundError, ValueError, KeyError) as exc:
        raise ValidationError(
            'Enter a valid IANA timezone (e.g. Asia/Kolkata, Europe/London).',
            code='invalid_time_zone',
        ) from exc


MAX_LOGO_BYTES = 2 * 1024 * 1024
ALLOWED_LOGO_FORMATS = {'JPEG', 'PNG', 'GIF', 'WEBP'}


def validate_logo_image(file):
    """Validate uploaded logo content using Pillow, not filename/content_type."""
    from PIL import Image, UnidentifiedImageError

    if file.size > MAX_LOGO_BYTES:
        raise ValidationError('Logo must be 2 MB or smaller.', code='logo_too_large')

    position = file.tell()
    file.seek(0)
    try:
        with Image.open(file) as image:
            image_format = image.format
            image.verify()
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as exc:
        raise ValidationError(
            'Upload a valid PNG, JPEG, GIF, or WEBP image.',
            code='invalid_logo_image',
        ) from exc
    finally:
        file.seek(position)

    if image_format not in ALLOWED_LOGO_FORMATS:
        raise ValidationError(
            'Upload a valid PNG, JPEG, GIF, or WEBP image.',
            code='invalid_logo_format',
        )
