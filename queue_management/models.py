import uuid

from django.conf import settings
from django.core.exceptions import ValidationError
from django.db import models
from django.utils import timezone

from businesses.models import Business
from businesses.utils import NormalizedPhoneMixin, PHONE_MAX_LENGTH, PHONE_VALIDATOR


class Customer(NormalizedPhoneMixin, models.Model):

    business = models.ForeignKey(
        Business,
        on_delete=models.CASCADE,
        related_name='customers'
    )
    name = models.CharField(max_length=150)
    phone = models.CharField(
        max_length=PHONE_MAX_LENGTH,
        validators=[PHONE_VALIDATOR],
    )
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'phone'],
                name='unique_customer_per_business'
            )
        ]

    def __str__(self):
        return f"{self.name} - {self.phone}"


class OTPVerification(NormalizedPhoneMixin, models.Model):

    business = models.ForeignKey(
        Business,
        on_delete=models.CASCADE,
        related_name='otp_verifications'
    )
    phone = models.CharField(
        max_length=PHONE_MAX_LENGTH,
        validators=[PHONE_VALIDATOR],
    )
    code_hash = models.CharField(max_length=128)
    expires_at = models.DateTimeField()
    attempts = models.PositiveIntegerField(default=0)
    verified_at = models.DateTimeField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    consumed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        indexes = [
            models.Index(
                fields=['business', 'phone', '-created_at'],
                name='otp_business_phone_recent_idx',
            ),
        ]

    @property
    def is_expired(self):
        return timezone.now() >= self.expires_at

    @property
    def is_verified(self):
        return self.verified_at is not None

    @property
    def is_consumed(self):
        return self.consumed_at is not None

    def __str__(self):
        return f"OTP for {self.phone}"


class QueueSession(models.Model):

    STATUS_CHOICES = [
        ('OPEN', 'Open'),
        ('PAUSED', 'Paused'),
        ('CLOSED', 'Closed'),
    ]

    service = models.ForeignKey(
        'businesses.Service',
        on_delete=models.CASCADE,
        related_name='queue_sessions'
    )
    session_date = models.DateField()
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='OPEN'
    )

    max_tokens = models.PositiveIntegerField(null=True, blank=True)
    last_token_number = models.PositiveIntegerField(default=0)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['service', 'session_date'],
                name='unique_service_session_per_day'
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=['OPEN', 'PAUSED', 'CLOSED']),
                name='qs_valid_status',
            ),
        ]
        indexes = [
            models.Index(
                fields=['status', 'session_date'],
                name='qs_status_date_idx',
            ),
        ]

    def __str__(self):
        return f"{self.service.name} - {self.session_date}"


class QueueTicket(models.Model):

    STATUS_CHOICES = [
        ('WAITING', 'Waiting'),
        ('SERVING', 'Serving'),
        ('COMPLETED', 'Completed'),
        ('SKIPPED', 'Skipped'),
        ('CANCELLED', 'Cancelled'),
    ]

    session = models.ForeignKey(
        QueueSession,
        on_delete=models.CASCADE,
        related_name='tickets'
    )
    customer = models.ForeignKey(
        Customer,
        on_delete=models.PROTECT,
        related_name='tickets'
    )
    created_by = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='created_tickets',
        help_text='Staff user who created a walk-in ticket; blank for online bookings.',
    )
    token_number = models.PositiveIntegerField()
    booking_reference = models.UUIDField(
        default=uuid.uuid4,
        unique=True,
        editable=False
    )
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default='WAITING'
    )
    booked_at = models.DateTimeField(auto_now_add=True)
    called_at = models.DateTimeField(null=True, blank=True)
    completed_at = models.DateTimeField(null=True, blank=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['session', 'token_number'],
                name='unique_token_number_per_session'
            ),
            models.UniqueConstraint(
                fields=['session'],
                condition=models.Q(status='SERVING'),
                name='unique_serving_ticket_per_session',
            ),
            models.CheckConstraint(
                condition=models.Q(status__in=[
                    'WAITING', 'SERVING', 'COMPLETED', 'SKIPPED', 'CANCELLED'
                ]),
                name='qt_valid_status',
            ),
        ]
        indexes = [
            models.Index(
                fields=['session', 'status', 'token_number'],
                name='qt_session_status_token_idx',
            ),
        ]
        ordering = ['token_number']

    def clean(self):
        super().clean()
        if self.session_id and self.customer_id:
            session_business_id = self.session.service.business_id
            if self.customer.business_id != session_business_id:
                raise ValidationError({
                    'customer': (
                        'Customer must belong to the same business as the '
                        'service for this queue session.'
                    )
                })

    def save(self, *args, **kwargs):
        self.full_clean()
        super().save(*args, **kwargs)

    def __str__(self):
        return f"Token {self.token_number} - {self.customer.name}"
