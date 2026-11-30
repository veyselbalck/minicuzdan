from django.urls import path

from . import views
from .metrics import metrics_view

urlpatterns = [
    path("health", views.health),
    path("metrics", metrics_view),
    path("accounts", views.AccountCreateView.as_view()),
    path("accounts/<int:pk>", views.AccountDetailView.as_view()),
    path("transfers", views.TransferCreateView.as_view()),
]
