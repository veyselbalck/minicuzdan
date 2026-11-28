from django.urls import path

from . import views

urlpatterns = [
    path("health", views.health),
    path("accounts", views.AccountCreateView.as_view()),
    path("accounts/<int:pk>", views.AccountDetailView.as_view()),
]
