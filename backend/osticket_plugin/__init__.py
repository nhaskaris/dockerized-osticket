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
    "activity": "Something was changed in the help desk, or someone signed in or out",
}
CHECKS = {
    "ticket.before_create": "A ticket is about to be opened: change its subject, or refuse it",
    "reply.before_post": "An agent's reply is about to be posted: refuse it",
    "password.before_set": "Someone chooses a new password: refuse it",
    "sign_in.before": "A sign-in, registration, password reset, subscription or guest ticket is about to be tried: refuse it (captcha)",
    "sign_in.after": "The password was right: ask for a new one",
}


def describe(handler: str) -> str:
    """"check:password.before_set" in words."""
    kind, _, name = handler.partition(":")
    if kind == "storage":
        return f"Attachment contents are kept by it (storage {name})"
    return {"on": EVENTS, "check": CHECKS}.get(kind, {}).get(name) or {
        "identify": "Signs in whoever the web server in front has authenticated",
        "challenge": "Shows something on the sign-in screens"}.get(kind, handler)


def on(event: str):
    """Run the function after `event` happens: f(event) with event.ticket, event.settings, event.message."""
    return _mark("__plugin_event__", event, EVENTS)


def check(name: str):
    """Run the function before something is saved: f(draft); draft.refuse("why") stops it."""
    return _mark("__plugin_check__", name, CHECKS)


def identify(function):
    """f(request) -> username or None: who the web server in front has already signed in."""
    function.__plugin_identify__ = "request"
    return function


def challenge(function):
    """f(settings) -> dict or None: what the sign-in screens have to show, such as a captcha widget."""
    function.__plugin_challenge__ = "show"
    return function


def storage(code: str, label: str):
    """A class that keeps file contents: read(key, attrs, settings) -> bytes, write(key, data, settings) -> attrs,
    delete(key, attrs, settings). `code` is the letter stored on each file."""
    if len(code) != 1 or code == "D":
        raise ValueError("A storage code is one character other than D")

    def decorate(cls):
        cls.__plugin_storage__, cls.label = code, label
        return cls

    return decorate


def _mark(attribute: str, name: str, known: dict):
    if name not in known:
        raise ValueError(f"Unknown event {name!r}; known: {', '.join(known)}")

    def decorate(function):
        setattr(function, attribute, (*getattr(function, attribute, ()), name))  # one function, several events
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
class Activity:
    actor_type: str  # "agent" or "user"
    actor_id: int
    action: str  # created, edited, deleted, viewed, login, logout
    object_type: str  # osTicket's letter: T ticket, U user, S agent, D department ...
    object_id: int
    ip: str
    path: str
    store: object = None

    def write_audit(self) -> None:
        """Keep it in osTicket's audit table (the one the audit plugin made)."""
        self.store(self)


@dataclass
class Request:
    headers: dict  # names in lower case
    ip: str
    settings: dict = field(default_factory=dict)


class _Refusable:
    def refuse(self, reason: str):
        raise Refused(reason)


@dataclass
class PasswordDraft(_Refusable):
    password: str
    username: str
    settings: dict = field(default_factory=dict)
    log: object = None


@dataclass
class SignInDraft(_Refusable):
    kind: str  # "agent", "user", "guest_ticket", "register", "reset" or "status"
    username: str
    ip: str
    token: str  # what the challenge widget produced
    settings: dict = field(default_factory=dict)
    log: object = None


@dataclass
class SignedIn:
    kind: str
    username: str
    password: str
    password_age_days: int | None
    new_password_required: bool = False
    settings: dict = field(default_factory=dict)
    log: object = None

    def require_new_password(self) -> None:
        self.new_password_required = True


@dataclass
class Event:
    name: str
    ticket: object  # see testing.FakeTicket for everything it offers
    settings: dict
    message: Message | None = None
    log: object = None
    activity: Activity | None = None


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
