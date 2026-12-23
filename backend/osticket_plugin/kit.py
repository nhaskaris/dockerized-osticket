"""The starter kit: a working plugin made from a template, instructions for a person or a coding agent, the settings
schema and a copy of this package, so it can be tested without a help desk."""

from __future__ import annotations

import io
import json
import re
import zipfile
from pathlib import Path

from . import CHECKS, EVENTS
from .manifest import ID, SCHEMA

PROMPT = "Read AGENTS.md in this folder, then change the plugin so that it: <describe what you want>"

TEMPLATES = {
    "ticket-action": {
        "name": "Do something on a ticket",
        "description": "Add a collaborator when a new ticket has a certain value in a field",
        "settings": [
            {"key": "field", "type": "text", "label": "Field variable name", "default": "project", "required": True},
            {"key": "value", "type": "text", "label": "Value to look for", "required": True},
            {"key": "email", "type": "text", "label": "E-mail to add", "required": True},
        ],
        "code": '''from osticket_plugin import on


@on("ticket.created")
def add_collaborator(event):
    ticket, settings = event.ticket, event.settings
    if ticket.field(settings["field"]).lower() == settings["value"].lower():
        ticket.add_collaborator(settings["email"])
''',
        "test": '''    def test_adds_the_collaborator(self):
        ticket = FakeTicket(fields={"project": "Alpha"})
        fire(HANDLERS, "ticket.created", {"field": "project", "value": "alpha", "email": "head@example.org"}, ticket)
        self.assertEqual(ticket.collaborators, ["head@example.org"])
''',
    },
    "notification": {
        "name": "Send a notification",
        "description": "Call another service when a ticket is opened",
        "settings": [
            {"key": "url", "type": "text", "label": "Address to call", "required": True},
            {"key": "token", "type": "secret", "label": "Token"},
        ],
        "code": '''import json
import urllib.request

from osticket_plugin import on


@on("ticket.created")
def notify(event):
    ticket, settings = event.ticket, event.settings
    if not settings["url"].startswith(("http://", "https://")):
        raise ValueError("The address must start with http:// or https://")
    body = json.dumps({"number": ticket.number, "subject": ticket.subject}).encode()
    headers = {"Content-Type": "application/json", "Authorization": f"Bearer {settings['token']}"}
    send(urllib.request.Request(settings["url"], data=body, headers=headers))


def send(request):
    with urllib.request.urlopen(request, timeout=5):
        pass
''',
        "test": '''    def test_calls_the_address(self):
        calls = []
        module.send = calls.append
        fire(HANDLERS, "ticket.created", {"url": "https://example.org/hook", "token": "t"})
        self.assertEqual(calls[0].full_url, "https://example.org/hook")
''',
    },
    "check": {
        "name": "Check before saving",
        "description": "Refuse new tickets whose subject holds certain words",
        "settings": [{"key": "words", "type": "textarea", "label": "Refused words, one per line", "required": True}],
        "code": '''from osticket_plugin import check


@check("ticket.before_create")
def refuse_words(draft):
    for word in draft.settings["words"].split():
        if word.lower() in draft.subject.lower():
            draft.refuse(f"A ticket about {word!r} cannot be opened here")
''',
        "test": '''    def test_refuses(self):
        with self.assertRaises(Refused):
            run_check(HANDLERS, "ticket.before_create", {"words": "lottery"}, subject="You won the lottery")
        run_check(HANDLERS, "ticket.before_create", {"words": "lottery"}, subject="Printer")
''',
    },
}

GUIDE = '''# Writing a plugin for this help desk

You are editing one plugin. It is this folder.

## Files
- `plugin.json` - id, name, version and the settings an administrator fills in (see `plugin.schema.json`).
- `plugin.py` - the code. Functions marked with `@on`, `@check`, `@identify`, `@challenge` or
  classes marked with `@storage` are what runs.
- `tests/test_plugin.py` - tests with a made-up ticket.
- `vendor/` - optional pure-Python libraries. Nothing is installed with pip on the server.
- `osticket_plugin/` - the SDK, for testing here. Do not change it; it is not uploaded.

## Events: `@on(name)`, `def f(event)`, run after the change is saved
{events}

`event.ticket`, `event.settings` (dict by setting key), `event.message` (`.text`, `.poster`, `.is_agent`; only for
reply.posted, message.posted and note.posted), `event.log` (a logger). For `activity` there is no ticket:
`event.activity` has `actor_type`, `actor_id`, `action`, `object_type`, `object_id`, `ip`, `path`, `write_audit()`.

## Checks: `@check(name)`, `def f(draft)`, run before saving
{checks}

`draft.subject` (may be changed for ticket.before_create), `draft.message`, `draft.requester_name`,
`draft.requester_email`, `draft.source`, `draft.topic`, `draft.settings`, `draft.log`, `draft.refuse(reason)`.
The reason is shown to the person, so write it for them.
`password.before_set` gets `password`, `username`; `sign_in.before` gets `kind` (`agent`, `user`, `guest_ticket`, `register`,
`reset` or `status`), `username`, `ip`, `token`;
`sign_in.after` gets `kind`, `username`, `password`, `password_age_days`, `require_new_password()`.

## Other hooks
- `@identify` `def f(request)`: return the username the web server in front vouches for, or None
  (`request.headers`, names in lower case; `request.ip`; `request.settings`). Never trust a header without a secret.
- `@challenge` `def f(settings)`: a dict the sign-in screens show (a captcha widget), or None.
- `@storage("X", "Label")` on a class with `read(key, attrs, settings)`, `write(key, data, settings)` (returns attrs)
  and `delete(key, attrs, settings)`. Give it a bool setting `new_files` to take new uploads.

## The ticket
Read: `id`, `number`, `subject`, `status`, `department`, `topic`, `priority`, `source`, `requester_name`,
`requester_email`, `field(variable_name)`.
Change: `set_field(variable_name, value)`, `add_collaborator(email, name="", active=True)`, `add_note(text, title="")`,
`remove_collaborator(email)`, `set_collaborator_active(email, active)`, `send_mail(email, subject, html)`.
Also: `collaborator_emails()`, `link_for(email)`, `fields_list()` (every answered field with its list item and that
item's properties), `list_items(list_name_or_id)`.
There is nothing else: do not import Django or the help desk's own modules, they change between versions.

## Rules
- Keep handlers quick: the person who caused the event waits for them. Always give network calls a timeout.
- Passwords and tokens are settings of type `secret`, never written in the code.
- Do not print or send ticket data anywhere the description does not say.
- An exception is logged and the help desk carries on; after 10 in a row the plugin is switched off.

## Finish
Use Python 3.9 or newer; nothing needs installing.
1. `python3 -m osticket_plugin test .` must print no problem.
2. Raise `version` in `plugin.json` if the plugin was installed before.
3. `python3 -m osticket_plugin pack .` writes the .zip to upload in Admin > Manage > Plugins.
'''


def files(template: str, plugin_id: str, name: str) -> dict[str, str]:
    if template not in TEMPLATES:
        raise ValueError(f"Unknown template; choose one of {', '.join(TEMPLATES)}")
    if not re.match(ID, plugin_id):
        raise ValueError("The id is 3 to 40 lower-case letters, digits and dashes, starting with a letter")
    chosen = TEMPLATES[template]
    manifest = {"id": plugin_id, "name": name or plugin_id, "version": "1.0", "description": chosen["description"],
                "settings": chosen["settings"]}
    helper = {"ticket-action": "FakeTicket, fire", "notification": "fire", "check": "Refused, run_check"}[template]
    test = f'''import unittest
from pathlib import Path

from osticket_plugin.loading import handlers, load_module
from osticket_plugin.testing import {helper}

module = load_module(Path(__file__).resolve().parents[1])
HANDLERS = handlers(module)


class PluginTest(unittest.TestCase):
{chosen["test"]}'''
    out = {
        "plugin.json": json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", "plugin.py": chosen["code"],
        "tests/test_plugin.py": test, "plugin.schema.json": json.dumps(SCHEMA, indent=2) + "\n",
        "AGENTS.md": GUIDE.format(events="\n".join(f"- `{k}`: {v}" for k, v in EVENTS.items()),
                                  checks="\n".join(f"- `{k}`: {v}" for k, v in CHECKS.items())),
    }
    for path in sorted(Path(__file__).parent.glob("*.py")):
        out[f"osticket_plugin/{path.name}"] = path.read_text(encoding="utf-8")
    return out


def build(template: str, plugin_id: str, name: str) -> bytes:
    buffer = io.BytesIO()
    with zipfile.ZipFile(buffer, "w", zipfile.ZIP_DEFLATED) as archive:
        for path, content in files(template, plugin_id, name).items():
            archive.writestr(f"{plugin_id}/{path}", content)
    return buffer.getvalue()
