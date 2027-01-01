from django.conf import settings
from django.core.validators import RegexValidator
from django.db import IntegrityError, models, transaction
from django.utils.text import slugify

from .utils import (
    DEFAULT_BUSINESS_TIME_ZONE,
    NormalizedPhoneMixin,
    PHONE_MAX_LENGTH,
    PHONE_VALIDATOR,
    validate_iana_time_zone,
)

TOKEN_PREFIX_VALIDATOR = RegexValidator(
    regex=r'^[A-Z0-9]+(?:-[A-Z0-9]+)*$',
    message=(
        'Use only uppercase letters, digits and single hyphens between them '
        '(e.g. DENT, LAB, HAIR-2).'
    ),
    code='invalid_token_prefix',
)


class Business(NormalizedPhoneMixin, models.Model):

    name = models.CharField(max_length=150)
    slug = models.SlugField(unique=True, blank=True)  # unique url identifier for each business

    business_type = models.CharField(max_length=100)

    phone = models.CharField(
        max_length=PHONE_MAX_LENGTH,
        validators=[PHONE_VALIDATOR],
    )
    email = models.EmailField(blank=True)

    address = models.TextField(blank=True)
    description = models.TextField(blank=True)

    logo = models.ImageField(
        upload_to='business_logos/',
        blank=True,
        null=True
    )

    time_zone = models.CharField(
        max_length=64,
        default=DEFAULT_BUSINESS_TIME_ZONE,
        validators=[validate_iana_time_zone],
        help_text='IANA timezone identifier (e.g. Asia/Kolkata, Europe/London).',
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def _generate_unique_slug(self):
        """Build a unique slug without modifying existing non-empty slugs."""
        max_length = self._meta.get_field('slug').max_length
        base = slugify(self.name)[:max_length].rstrip('-') or 'business'

        queryset = (
            type(self).objects.exclude(pk=self.pk)
            if self.pk
            else type(self).objects.all()
        )

        candidate = base
        suffix = 2
        while queryset.filter(slug=candidate).exists():
            tail = f'-{suffix}'
            candidate = f'{base[:max_length - len(tail)].rstrip("-")}{tail}'
            suffix += 1

        return candidate

    def save(self, *args, **kwargs):
        if not self.slug:
            # Retry on concurrent creation of the same slug.
            for _ in range(5):
                self.slug = self._generate_unique_slug()
                try:
                    with transaction.atomic():
                        return super().save(*args, **kwargs)
                except IntegrityError:
                    self.slug = ''

            # Final attempt outside the catch so any real error is surfaced.
            self.slug = self._generate_unique_slug()

        return super().save(*args, **kwargs)

    def __str__(self):
        return self.name


class BusinessMembership(models.Model):

    ROLE_CHOICES = [
        ('OWNER', 'Owner'),
        ('MANAGER', 'Manager'),
        ('STAFF', 'Staff'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='business_memberships'
    )

    business = models.ForeignKey(
        Business,
        on_delete=models.CASCADE,
        related_name='memberships'
    )

    role = models.CharField(
        max_length=20,
        choices=ROLE_CHOICES
    )

    is_active = models.BooleanField(default=True)

    joined_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'business')
        constraints = [
            models.CheckConstraint(
                condition=models.Q(role__in=['OWNER', 'MANAGER', 'STAFF']),
                name='bm_valid_role',
            ),
        ]
        indexes = [
            models.Index(
                fields=['business', 'is_active', 'role'],
                name='bm_business_active_role_idx',
            ),
        ]

    def __str__(self):
        return f"{self.user.username} - {self.business.name} ({self.role})"


class Service(models.Model):

    business = models.ForeignKey(
        Business,
        on_delete=models.CASCADE,
        related_name='services'
    )

    name = models.CharField(max_length=150)

    description = models.TextField(blank=True)

    estimated_duration = models.PositiveIntegerField(
        help_text="Estimated service duration in minutes"
    )

    token_prefix = models.CharField(
        max_length=10,
        blank=True,
        default='',
        validators=[TOKEN_PREFIX_VALIDATOR],
        help_text='Optional short uppercase prefix for tokens (e.g. DENT, LAB, HAIR-2).',
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['business', 'token_prefix'],
                condition=~models.Q(token_prefix=''),
                name='unique_service_prefix_per_business',
            ),
        ]
        indexes = [
            models.Index(
                fields=['business', 'is_active', 'name'],
                name='service_business_active_idx',
            ),
        ]

    def __str__(self):
        return f"{self.name} - {self.business.name}"
