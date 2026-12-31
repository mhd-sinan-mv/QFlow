from django.contrib import admin

from .models import (
    Customer,
    OTPVerification,
    QueueSession,
    QueueTicket
)


@admin.register(Customer)
class CustomerAdmin(admin.ModelAdmin):
    list_display = ('name', 'phone', 'business', 'created_at')
    search_fields = ('name', 'phone')
    list_filter = ('business',)


@admin.register(OTPVerification)
class OTPVerificationAdmin(admin.ModelAdmin):
    list_display = (
        'phone',
        'business',
        'attempts',
        'verified_at',
        'expires_at'
    )

    readonly_fields = ('code_hash', 'created_at', 'verified_at', 'consumed_at')


@admin.register(QueueSession)
class QueueSessionAdmin(admin.ModelAdmin):
    list_display = (
        'service',
        'session_date',
        'status',
        'last_token_number',
        'max_tokens'
    )

    list_filter = ('status', 'session_date')


@admin.register(QueueTicket)
class QueueTicketAdmin(admin.ModelAdmin):
    list_display = (
        'token_number',
        'customer',
        'session',
        'created_by',
        'status',
        'booking_reference',
        'booked_at'
    )

    list_filter = ('status', 'booked_at')
    search_fields = (
        'customer__name',
        'customer__phone',
        'booking_reference'
    )