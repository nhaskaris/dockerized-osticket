"""What a plugin is written against. Plain Python with no other dependency, so a copy ships in the starter kit and plugins
can be written and tested on any computer."""

from __future__ import annotations

from dataclasses import dataclass, field

EVENTS = {
    "ticket.created": "A ticket was opened (by an agent, a user or by e-mail)",
    "ticket.closed": "A ticket was closed",
    "ticket.reopened": "A closed ticket was opened again",
    "ticket.assigned": "A ticket was given to an agent or a team",
    "ticket.transferred": "A ticket moved to another department",
    "ticket.edited": "A field or the owner of a ticket was changed",
    "reply.posted": "An agent replied to the user",
    "message.posted": "The user wrote on an existing ticket",
    "note.posted": "An agent added an internal note",
}
CHECKS = {
    "ticket.before_create": "A ticket is about to be opened: change its subject, or refuse it",
    "reply.before_post": "An agent's reply is about to be posted: refuse it",
}


def on(event: str):
    """Run the function after `event` happens: f(event) with event.ticket, event.settings, event.message."""
    return _mark("__plugin_event__", event, EVENTS)


def check(name: str):
    """Run the function before something is saved: f(draft); draft.refuse("why") stops it."""
    return _mark("__plugin_check__", name, CHECKS)


def _mark(attribute: str, name: str, known: dict):
    if name not in known:
        raise ValueError(f"Unknown event {name!r}; known: {', '.join(known)}")

    def decorate(function):
        setattr(function, attribute, name)
        return function

    return decorate


class Refused(Exception):
    pass


@dataclass
class Message:
    text: str  # as stored: may be HTML
    poster: str
    is_agent: bool


@dataclass
class Event:
    name: str
    ticket: object  # see testing.FakeTicket for everything it offers
    settings: dict
    message: Message | None = None
    log: object = None


@dataclass
class Draft:
    subject: str
    message: str
    requester_name: str
    requester_email: str
    source: str
    topic: str
    settings: dict = field(default_factory=dict)
    log: object = None

    def refuse(self, reason: str):
        raise Refused(reason)
