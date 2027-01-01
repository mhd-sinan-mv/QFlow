from django.urls import path

from .views import (
    business_detail,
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
    path("<slug:slug>/services/", service_list, name="service_list"),
    path("<slug:slug>/services/create/", service_create, name="service_create"),
    path("<slug:slug>/services/<int:service_id>/edit/", service_edit, name="service_edit"),
    path("<slug:slug>/services/<int:service_id>/toggle-status/", service_toggle_status, name="service_toggle_status"),
]
