from django.urls import path

from . import views

urlpatterns = [
    path("auth/config", views.AuthConfig.as_view(), name="auth-config"),
    path("auth/sessions", views.SessionCreate.as_view(), name="auth-sessions"),
    path("auth/sessions/current", views.SessionCurrent.as_view(), name="auth-session-current"),
    path("me", views.Me.as_view(), name="me"),
    path("me/password", views.MePassword.as_view(), name="me-password"),
    path("tickets", views.TicketList.as_view(), name="tickets"),
    path("tickets/<int:ticket_id>", views.TicketDetail.as_view(), name="ticket"),
]
