import html
import re

from osticket_plugin import on


def normal(text):
    return re.sub(r"[\W_]+", "", str(text).casefold())


def project_of(ticket, settings):
    """The chosen item of the project list, preferring the configured field names in their order."""
    wanted = [normal(n) for n in str(settings.get("project_field_name", "")).split(",") if normal(n)]
    listed = {item["id"] for item in ticket.list_items(settings.get("project_list", ""))}
    answers = [a for a in ticket.fields_list() if a["item"] and a["item"]["id"] in listed]
    for name in wanted:
        for answer in answers:
            if name in (normal(answer["name"]), normal(answer["label"])):
                return answer["item"]
    return answers[0]["item"] if answers else None


def head_of(item, settings):
    properties = item["properties"]
    value = str(properties.get(settings.get("head_email_property", ""), "")).strip()
    if "@" not in value:
        value = next((str(v).strip() for v in properties.values() if "@" in str(v)), "")
    return value.lower()


def head_name(item, email):
    for key in ("head_name", "head_fullname", "name"):
        if item["properties"].get(key):
            return str(item["properties"][key])
    return re.sub(r"[._-]+", " ", email.split("@")[0])


@on("ticket.created")
@on("ticket.edited")
def sync(event):
    ticket, settings = event.ticket, event.settings
    project = project_of(ticket, settings)
    if not project or not (head := head_of(project, settings)):
        return
    others = {head_of(item, settings) for item in ticket.list_items(settings.get("project_list", ""))
              if item["id"] != project["id"]} - {head, ""}
    for email in ticket.collaborator_emails():
        if email in others:
            ticket.remove_collaborator(email)
    active = not settings.get("inactive")
    if not ticket.add_collaborator(head, head_name(project, head), active=active):
        if not active:
            ticket.set_collaborator_active(head, False)
        return
    values = {"number": ticket.number, "subject": ticket.subject, "project": project["value"], "owner": ticket.requester_name,
              "link": ticket.link_for(head)}

    def fill(template, escape):
        return re.sub(r"\{(\w+)\}", lambda m: escape(str(values.get(m[1], m[0]))), str(template))

    if not ticket.send_mail(head, fill(settings.get("subject", ""), str), fill(settings.get("body", ""), html.escape)):
        event.log.warning("Could not e-mail %s about ticket %s", head, ticket.number)
