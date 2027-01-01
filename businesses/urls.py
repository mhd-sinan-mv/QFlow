from django.urls import path

from .views import business_detail, register_business

app_name = "businesses"

urlpatterns = [
    path("register/", register_business, name="register"),
    path("<slug:slug>/", business_detail, name="detail"),
]
