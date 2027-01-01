from django.urls import path

from queue_management.views import (
    call_next_view,
    cancel_view,
    complete_view,
    session_close,
    session_create,
    session_detail,
    session_list,
    session_pause,
    session_resume,
    skip_view,
    walk_in_register,
)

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
    path("<slug:slug>/sessions/", session_list, name="session_list"),
    path("<slug:slug>/sessions/create/", session_create, name="session_create"),
    path("<slug:slug>/sessions/<int:session_id>/", session_detail, name="session_detail"),
    path("<slug:slug>/sessions/<int:session_id>/pause/", session_pause, name="session_pause"),
    path("<slug:slug>/sessions/<int:session_id>/resume/", session_resume, name="session_resume"),
    path("<slug:slug>/sessions/<int:session_id>/close/", session_close, name="session_close"),
    path(
        "<slug:slug>/sessions/<int:session_id>/walk-in/",
        walk_in_register,
        name="walk_in_register",
    ),
    path(
        "<slug:slug>/sessions/<int:session_id>/call-next/",
        call_next_view,
        name="call_next_ticket",
    ),
    path(
        "<slug:slug>/sessions/<int:session_id>/tickets/<int:ticket_id>/complete/",
        complete_view,
        name="complete_ticket",
    ),
    path(
        "<slug:slug>/sessions/<int:session_id>/tickets/<int:ticket_id>/skip/",
        skip_view,
        name="skip_ticket",
    ),
    path(
        "<slug:slug>/sessions/<int:session_id>/tickets/<int:ticket_id>/cancel/",
        cancel_view,
        name="cancel_ticket",
    ),
]
