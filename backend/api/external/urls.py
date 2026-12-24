"""The paths PHP's api/http.php answered."""

from django.urls import re_path

from . import catalog, cron, tickets

P = r"^(?:http\.php/)?"
urlpatterns = [
    re_path(P + r"tickets\.(?:json|xml)$", tickets.Create.as_view()),
    re_path(P + r"tickets/list\.(?:json|xml)$", tickets.TicketList.as_view()),
    re_path(P + r"tickets/topics(?:\.(?:json|xml))?$", catalog.Topics.as_view()),
    re_path(P + r"tickets/departments(?:\.(?:json|xml))?$", catalog.Departments.as_view()),
    re_path(P + r"tickets/teams(?:\.(?:json|xml))?$", catalog.Teams.as_view()),
    re_path(P + r"tickets/(?P<ref>[\w-]+)/reply(?:\.(?:json|xml))?$", tickets.Reply.as_view()),
    re_path(P + r"tickets/(?P<ref>[\w-]+)/assign(?:\.(?:json|xml))?$", tickets.Assign.as_view()),
    re_path(P + r"tickets/(?P<ref>[\w-]+)/attachments/(?P<file_id>\d+)$", tickets.TicketFile.as_view()),
    re_path(P + r"tickets/(?P<ref>[\w-]+)\.(?:json|xml)$", tickets.TicketDetail.as_view()),
    re_path(P + r"lists(?:\.(?:json|xml))?$", catalog.Lists.as_view()),
    re_path(P + r"lists/(?P<list_id>\d+)(?:\.(?:json|xml))?$", catalog.ListValues.as_view()),
    re_path(P + r"filters(?:\.(?:json|xml))?$", catalog.FilterCollection.as_view()),
    re_path(P + r"filters/fields(?:\.(?:json|xml))?$", catalog.FilterFields.as_view()),
    re_path(P + r"filters/(?P<pk>\d+)(?:\.(?:json|xml))?$", catalog.FilterItem.as_view()),
    re_path(P + r"tasks/cron$", cron.Cron.as_view()),
]
