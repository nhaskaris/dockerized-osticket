import json
import re
from dataclasses import dataclass, field

from osticket.models import Filter, FilterAction, FilterRule, FormEntryValue, FormField, UserEmail

from . import banlist
from .problems import Problem

DEPT_ACTIVE = 0x4
MAX_SUBJECT = 100_000  # the longest text a pattern is run against (regex patterns are admin-written, the text is not)


@dataclass
class Outcome:
    values: dict = field(default_factory=dict)
    matched: list = field(default_factory=list)


def _preg(subject: str, pattern: str):
    """preg_match(): 1, 0, or False for a pattern that does not compile."""
    if len(pattern) < 2 or pattern[0].isalnum():
        return False
    delim = pattern[0]
    end = {"(": ")", "[": "]", "{": "}", "<": ">"}.get(delim, delim)
    stop = pattern.rfind(end)
    if stop <= 0:
        return False
    flags = 0
    for ch in pattern[stop + 1:]:
        flags |= {"i": re.I, "m": re.M, "s": re.S, "x": re.X}.get(ch, 0)
    try:
        return 1 if re.search(pattern[1:stop], subject[:MAX_SUBJECT], flags) else 0
    except re.error:
        return False


def _test(how: str, subject: str, needle: str) -> bool:
    low, find = subject.lower(), needle.lower()
    if how == "equal":
        return low == find
    if how == "not_equal":
        return low != find
    if how == "contains":
        return find in low
    if how == "dn_contain":
        return find not in low
    if how == "starts":
        return low.startswith(find)
    if how == "ends":
        return low.endswith(find)
    result = _preg(subject, needle)
    return result == 1 if how == "match" else result != 1
    # "not_match" is a match unless the pattern matched, so an invalid pattern counts as a match, like the PHP


KNOWN = {"equal", "not_equal", "contains", "dn_contain", "starts", "ends", "match", "not_match"}


def matches(flt: Filter, rules: list[FilterRule], what: dict) -> bool:
    result = False
    for rule in rules:
        if rule.how not in KNOWN:
            continue
        if _test(rule.how, str(what.get(rule.what) or ""), rule.val):
            result = True
            if not flt.match_all_rules:
                break
        elif flt.match_all_rules:
            result = False
            break
    return result


def _complete(what: dict, address: str, topic_id: int | None) -> dict:
    """What the rules can name, as in the PHP: the help topic, the user's and organization's details, the built-in fields."""
    from .create import org_for_domain

    seen = dict(what)
    if topic_id:
        seen["topicId"] = str(topic_id)
    found = UserEmail.objects.filter(address__iexact=address).select_related("user").first() if address else None
    org_id = (found.user.org_id if found else None) or getattr(org_for_domain(address), "pk", None)
    for kind, owner in (("U", found.user_id if found else None), ("O", org_id)):
        if owner:
            for row in FormEntryValue.objects.filter(entry__object_type=kind, entry__object_id=owner):
                seen.setdefault(f"field.{row.field_id}", row.value or "")
    columns = {"name": "name", "email": "email", "subject": "subject", "message": "body"}
    for pk, name in FormField.objects.filter(form__type__in=("U", "T"), name__in=columns).values_list("pk", "name"):
        if columns[name] in what:
            seen[f"field.{pk}"] = what[columns[name]]
    return seen


def _config(action: FilterAction) -> dict:
    try:
        data = json.loads(action.configuration or "{}")
    except ValueError:
        return {}
    return data if isinstance(data, dict) else {}


def evaluate(what: dict, address: str, *, target: str = "Web", email_id: int | None = None,
             topic_id: int | None = None) -> Outcome:
    from osticket.models import Department, HelpTopic

    if banlist.is_banned(address):
        raise Problem(403, "rejected", "This help desk is for use by authorized users only")
    seen = _complete(what, address, topic_id)
    out = Outcome()
    candidates = Filter.objects.filter(isactive=1, target__in=("Any", target))
    if email_id:
        candidates = candidates.filter(email_id__in=(0, email_id))
    for flt in candidates.order_by("execorder", "pk"):
        if flt.name == banlist.NAME:
            continue  # handled above, and it only has a "reject" action
        rules = list(FilterRule.objects.filter(filter=flt, isactive=1).order_by("pk"))
        if not matches(flt, rules, seen):
            continue
        actions = list(FilterAction.objects.filter(filter=flt).order_by("sort", "pk"))
        out.matched.append((flt, actions))
        for action in actions:
            cfg = _config(action)
            kind = action.type
            if kind == "reject":
                raise Problem(403, "rejected", "This help desk is for use by authorized users only")
            if kind == "dept" and cfg.get("dept_id"):
                dept = Department.objects.filter(pk=cfg["dept_id"]).first()
                if dept and dept.flags & DEPT_ACTIVE:
                    out.values["department"] = dept.pk
            elif kind == "topic" and cfg.get("topic_id"):
                topic = HelpTopic.objects.filter(pk=cfg["topic_id"]).first()
                if topic and (topic.flags or 0) & 0x2:
                    out.values["topic"] = topic.pk
            elif kind == "pri" and cfg.get("priority"):
                out.values["priority"] = int(cfg["priority"])
            elif kind == "sla" and cfg.get("sla_id"):
                out.values["sla"] = int(cfg["sla_id"])
            elif kind == "status" and cfg.get("status_id"):
                out.values["status"] = int(cfg["status_id"])
            elif kind == "agent" and cfg.get("staff_id"):
                out.values["staff"] = int(cfg["staff_id"])
            elif kind == "team" and cfg.get("team_id"):
                out.values["team"] = int(cfg["team_id"])
            elif kind == "canned" and cfg.get("canned_id"):
                out.values["canned"] = int(cfg["canned_id"])
            elif kind == "noresp":
                out.values["autorespond"] = False
            elif kind == "replyto":
                wanted = (what.get("reply-to") or "").strip()
                if wanted and what.get("email") and wanted.lower() != str(what["email"]).lower():
                    changed = {**what, "email": wanted}
                    if what.get("reply-to-name"):
                        changed["name"] = what["reply-to-name"]
                    again = evaluate(changed, wanted, target=target, email_id=email_id, topic_id=topic_id)
                    again.values["email"], again.values["name"] = wanted, changed.get("name", "")
                    return again
        if flt.stop_onmatch:
            break
    return out


def describe(action: FilterAction, filter_name: str) -> dict | None:
    from osticket.models import Department, HelpTopic, Sla, Staff, Team, TicketPriority, TicketStatus

    cfg = _config(action)
    table = {
        "dept": ("dept_id", Department, "Department", lambda o: o.name),
        "pri": ("priority", TicketPriority, "Priority", lambda o: o.priority_desc),
        "sla": ("sla_id", Sla, "SLA", lambda o: o.name),
        "team": ("team_id", Team, "Team", lambda o: o.name),
        "agent": ("staff_id", Staff, "Agent", lambda o: " ".join(filter(None, [o.firstname, o.lastname]))),
        "topic": ("topic_id", HelpTopic, "Topic", lambda o: o.topic),
        "status": ("status_id", TicketStatus, "Ticket Status", lambda o: o.name),
    }
    if action.type not in table or not cfg.get(table[action.type][0]):
        return None
    key, model, label, name_of = table[action.type]
    obj = model.objects.filter(pk=cfg[key]).first()
    return {"value": name_of(obj) if obj else False, "filter": filter_name, "type": label}
