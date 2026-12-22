"""Run a plugin's handlers against a made-up ticket, without a help desk."""

from __future__ import annotations

import logging

from . import Draft, Event, Message, Refused


class FakeTicket:
    def __init__(self, **values):
        self.id, self.number, self.subject = 1, "100001", "Printer is on fire"
        self.status, self.department, self.topic, self.priority, self.source = "Open", "Support", "General", "Normal", "Web"
        self.requester_name, self.requester_email = "Karen Customer", "karen@example.org"
        self.fields: dict[str, str] = {}
        self.collaborators: list[str] = []
        self.notes: list[str] = []
        self.answers: list[dict] = []  # like fields(): name, label, type, list_id, item
        self.lists: dict[str, list[dict]] = {}
        self.inactive: set[str] = set()
        self.sent: list[tuple[str, str, str]] = []
        for key, value in values.items():
            setattr(self, key, value)

    def field(self, name: str) -> str:
        """The value of a custom field of the ticket, by its variable name; "" when empty or unknown."""
        return self.fields.get(name, "")

    def set_field(self, name: str, value) -> None:
        self.fields[name] = str(value)

    def fields_list(self) -> list[dict]:
        return self.answers

    def list_items(self, name_or_id) -> list[dict]:
        return self.lists.get(str(name_or_id), [])

    def collaborator_emails(self) -> list[str]:
        return list(self.collaborators)

    def add_collaborator(self, email: str, name: str = "", active: bool = True) -> bool:
        address = email.lower()
        if address == self.requester_email or address in self.collaborators:
            return False
        self.collaborators.append(address)
        self.set_collaborator_active(address, active)
        return True

    def set_collaborator_active(self, email: str, active: bool) -> None:
        self.inactive.discard(email.lower()) if active else self.inactive.add(email.lower())

    def remove_collaborator(self, email: str) -> None:
        if email.lower() in self.collaborators:
            self.collaborators.remove(email.lower())

    def link_for(self, email: str) -> str:
        return f"https://help.example.org/view.php?id={self.id}"

    def send_mail(self, email: str, subject: str, html: str) -> bool:
        self.sent.append((email, subject, html))
        return True

    def add_note(self, text: str, title: str = "") -> None:
        self.notes.append(text)


def fire(handlers: dict, event: str, settings: dict, ticket: FakeTicket | None = None, message: str = "Hello") -> FakeTicket:
    ticket = ticket or FakeTicket()
    body = Message(message, ticket.requester_name, False) if event.endswith(".posted") else None
    for function in handlers.get(f"on:{event}", []):
        function(Event(event, ticket, dict(settings), body, logging.getLogger("plugin")))
    return ticket


def run_check(handlers: dict, name: str, settings: dict, **values) -> Draft:
    """Returns the draft as the plugin left it; raises Refused when it refuses."""
    draft = Draft(**{"subject": "Printer is on fire", "message": "Please help", "requester_name": "Karen Customer",
                     "requester_email": "karen@example.org", "source": "Web", "topic": "General"} | values)
    draft.settings, draft.log = dict(settings), logging.getLogger("plugin")
    for function in handlers.get(f"check:{name}", []):
        function(draft)
    return draft


__all__ = ["FakeTicket", "Refused", "fire", "run_check"]
