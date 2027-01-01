from django.urls import path

from .views import (
    business_detail,
    business_settings,
    member_add,
    member_change_role,
    member_list,
    member_toggle_status,
    register_business,
    service_create,
    service_edit,
    service_list,
    service_toggle_status,
)

app_name = "businesses"

urlpatterns = [
    path("register/", register_business, name="register"),
    path("<slug:slug>/", business_detail, name="detail"),
    path("<slug:slug>/settings/", business_settings, name="business_settings"),
    path("<slug:slug>/services/", service_list, name="service_list"),
    path("<slug:slug>/services/create/", service_create, name="service_create"),
    path("<slug:slug>/services/<int:service_id>/edit/", service_edit, name="service_edit"),
    path("<slug:slug>/services/<int:service_id>/toggle-status/", service_toggle_status, name="service_toggle_status"),
    path("<slug:slug>/members/", member_list, name="member_list"),
    path("<slug:slug>/members/add/", member_add, name="member_add"),
    path("<slug:slug>/members/<int:membership_id>/change-role/", member_change_role, name="member_change_role"),
    path("<slug:slug>/members/<int:membership_id>/toggle-status/", member_toggle_status, name="member_toggle_status"),
]
