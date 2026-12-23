"""The paths PHP's api/http.php answered."""

from django.urls import re_path

from . import catalog, cron, tickets

P = r"^(?:http\.php/)?"
urlpatterns = [
    re_path(P + r"tickets\.json$", tickets.Create.as_view()),
    re_path(P + r"tickets/list\.json$", tickets.TicketList.as_view()),
    re_path(P + r"tickets/topics(?:\.json)?$", catalog.Topics.as_view()),
    re_path(P + r"tickets/departments(?:\.json)?$", catalog.Departments.as_view()),
    re_path(P + r"tickets/teams(?:\.json)?$", catalog.Teams.as_view()),
    re_path(P + r"tickets/(?P<ref>[\w-]+)/reply(?:\.json)?$", tickets.Reply.as_view()),
    re_path(P + r"tickets/(?P<ref>[\w-]+)/assign(?:\.json)?$", tickets.Assign.as_view()),
    re_path(P + r"tickets/(?P<ref>[\w-]+)/attachments/(?P<file_id>\d+)$", tickets.TicketFile.as_view()),
    re_path(P + r"tickets/(?P<ref>[\w-]+)\.json$", tickets.TicketDetail.as_view()),
    re_path(P + r"lists(?:\.json)?$", catalog.Lists.as_view()),
    re_path(P + r"lists/(?P<list_id>\d+)(?:\.json)?$", catalog.ListValues.as_view()),
    re_path(P + r"filters(?:\.json)?$", catalog.FilterCollection.as_view()),
    re_path(P + r"filters/fields$", catalog.FilterFields.as_view()),
    re_path(P + r"filters/(?P<pk>\d+)(?:\.json)?$", catalog.FilterItem.as_view()),
    re_path(P + r"tasks/cron$", cron.Cron.as_view()),
]
