from django.urls import path

from . import ticket_views, views

urlpatterns = [
    path("auth/config", views.AuthConfig.as_view(), name="auth-config"),
    path("auth/sessions", views.SessionCreate.as_view(), name="auth-sessions"),
    path("auth/sessions/current", views.SessionCurrent.as_view(), name="auth-session-current"),
    path("me", views.Me.as_view(), name="me"),
    path("me/password", views.MePassword.as_view(), name="me-password"),
    path("tickets", views.TicketList.as_view(), name="tickets"),
    path("tickets/bulk", ticket_views.TicketBulk.as_view(), name="tickets-bulk"),
    path("tickets/<int:ticket_id>", ticket_views.TicketItem.as_view(), name="ticket"),
    path("tickets/<int:ticket_id>/entries", ticket_views.TicketEntries.as_view(), name="ticket-entries"),
    path("tickets/<int:ticket_id>/options", ticket_views.TicketOptions.as_view(), name="ticket-options"),
    path("tickets/<int:ticket_id>/reply-options", ticket_views.ReplyOptions.as_view(), name="ticket-reply-options"),
]
