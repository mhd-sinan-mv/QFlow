"""Shared helpers for phone normalization and validation."""

import re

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
