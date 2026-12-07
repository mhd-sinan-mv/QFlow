from django.contrib import admin



from businesses.models import *

@admin.register(Business)
class BusinessAdmin(admin.ModelAdmin):
    list_display = ('name', 'business_type', 'phone', 'is_active')
    search_fields = ('name', 'phone')
    list_filter = ('business_type', 'is_active')


@admin.register(BusinessMembership)
class BusinessMembershipAdmin(admin.ModelAdmin):
    list_display = ('user', 'business', 'role', 'is_active')
    list_filter = ('role', 'is_active')

@admin.register(Service)
class ServiceAdmin(admin.ModelAdmin):

    list_display = (
        'name',
        'business',
        'estimated_duration',
        'is_active'
    )

    list_filter = ('business', 'is_active')

    search_fields = ('name', 'business__name')