from django.urls import path

from .views import QFlowLoginView, QFlowLogoutView, home, register

app_name = "accounts"

urlpatterns = [
    path("register/", register, name="register"),
    path("login/", QFlowLoginView.as_view(), name="login"),
    path("logout/", QFlowLogoutView.as_view(), name="logout"),
    path("home/", home, name="home"),
]
