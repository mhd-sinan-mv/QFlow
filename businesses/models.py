from django.db import models
from django.db import models
from django.conf import settings
from django.utils.text import slugify


class Business(models.Model):

    name = models.CharField(max_length=150)
    slug = models.SlugField(unique=True, blank=True) #unique url identifier for each business

    business_type = models.CharField(max_length=100)

    phone = models.CharField(max_length=15)
    email = models.EmailField(blank=True)

    address = models.TextField(blank=True)
    description = models.TextField(blank=True)

    logo = models.ImageField(
        upload_to='business_logos/',
        blank=True,
        null=True
    )

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    def save(self, *args, **kwargs):
        if not self.slug:
            self.slug = slugify(self.name)
        super().save(*args, **kwargs)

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

    is_active = models.BooleanField(default=True)

    created_at = models.DateTimeField(auto_now_add=True)

    def __str__(self):
        return f"{self.name} - {self.business.name}"