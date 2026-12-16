from django.urls import path

from . import ticket_views, views

urlpatterns = [
    path("auth/config", views.AuthConfig.as_view(), name="auth-config"),
    path("auth/sessions", views.SessionCreate.as_view(), name="auth-sessions"),
    path("auth/sessions/current", views.SessionCurrent.as_view(), name="auth-session-current"),
    path("me", views.Me.as_view(), name="me"),
    path("me/password", views.MePassword.as_view(), name="me-password"),
    path("tickets", ticket_views.TicketCollection.as_view(), name="tickets"),
    path("tickets/create-options", ticket_views.CreateOptions.as_view(), name="ticket-create-options"),
    path("help-topics/<int:topic_id>/form", ticket_views.TopicForm.as_view(), name="topic-form"),
    path("tickets/bulk", ticket_views.TicketBulk.as_view(), name="tickets-bulk"),
    path("tickets/<int:ticket_id>", ticket_views.TicketItem.as_view(), name="ticket"),
    path("tickets/<int:ticket_id>/entries", ticket_views.TicketEntries.as_view(), name="ticket-entries"),
    path("tickets/<int:ticket_id>/transfer", ticket_views.TicketTransfer.as_view(), name="ticket-transfer"),
    path("tickets/<int:ticket_id>/requester", ticket_views.TicketRequester.as_view(), name="ticket-requester"),
    path("tickets/<int:ticket_id>/collaborators", ticket_views.TicketCollaborators.as_view(), name="ticket-collaborators"),
    path("tickets/<int:ticket_id>/collaborators/<int:user_id>", ticket_views.TicketCollaborator.as_view(), name="ticket-collaborator"),
    path("tickets/<int:ticket_id>/ban", ticket_views.TicketBan.as_view(), name="ticket-ban"),
    path("tickets/<int:ticket_id>/relations", ticket_views.TicketRelations.as_view(), name="ticket-relations"),
    path("tickets/<int:ticket_id>/merge", ticket_views.TicketMerge.as_view(), name="ticket-merge"),
    path("tickets/<int:ticket_id>/canned-responses/<int:canned_id>", ticket_views.CannedResponseText.as_view(), name="ticket-canned"),
    path("tickets/<int:ticket_id>/fields", ticket_views.TicketFields.as_view(), name="ticket-fields"),
    path("tickets/<int:ticket_id>/fields/<str:key>", ticket_views.TicketField.as_view(), name="ticket-field"),
    path("uploads", ticket_views.Uploads.as_view(), name="uploads"),
    path("tickets/<int:ticket_id>/attachments/<int:attachment_id>", ticket_views.AttachmentDownload.as_view(), name="attachment"),
    path("tickets/<int:ticket_id>/options", ticket_views.TicketOptions.as_view(), name="ticket-options"),
    path("tickets/<int:ticket_id>/reply-options", ticket_views.ReplyOptions.as_view(), name="ticket-reply-options"),
]
