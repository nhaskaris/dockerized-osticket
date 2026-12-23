"""Canned responses managed by agents (class.canned.php)."""

import json

from django.db import transaction
from django.utils import timezone
from django.utils.html import escape, strip_tags

from osticket.models import Attachment, CannedResponse, Department, FilterAction, StaffDeptAccess

from . import actions, content_i18n, kb_files, richtext
from .directory import invalid
from .exports import stamp
from .i18n.current import say
from .permissions import _perms
from .problems import Problem

MANAGE = "canned.manage"
SORTS = ("title", "status", "department", "updated")


def base(pk: int) -> str:
    return f"/api/v1/canned-responses/{pk}"


def _roles(staff) -> dict[int | None, set[str]]:
    roles = {staff.dept_id: _perms(staff.role)}
    for access in StaffDeptAccess.objects.filter(staff_id=staff.pk).select_related("role"):
        roles[access.dept_id] = _perms(access.role)
    return roles


def managed_departments(staff) -> set[int]:
    return {dept for dept, perms in _roles(staff).items() if dept and MANAGE in perms}


def require(staff) -> None:
    if not actions.core_flag("enable_canned_responses", True) or not any(MANAGE in p for p in _roles(staff).values()):
        raise Problem(403, "forbidden", "Action denied. Contact admin for access")


def can_manage_dept(staff, dept_id: int | None) -> bool:
    """A response for all departments may be managed by anyone who manages canned responses somewhere."""
    return not dept_id or dept_id in managed_departments(staff)


def find(staff, pk: int) -> CannedResponse:
    canned = CannedResponse.objects.filter(pk=pk).first()
    if canned is None:
        raise Problem(404, "not-found", "Canned Response: Unknown or invalid ID.")
    if not can_manage_dept(staff, canned.dept_id):
        raise Problem(403, "forbidden", "Action denied. Contact admin for access")
    return canned


def rows(staff, ordering: str) -> list[dict]:
    key = ordering.lstrip("-")
    if key not in SORTS:
        raise Problem(422, "invalid", say('ordering must be one of %s', ', '.join(SORTS)))
    mine = managed_departments(staff)
    found = [c for c in CannedResponse.objects.all() if not c.dept_id or c.dept_id in mine]
    names = {d.pk: content_i18n.dept_name(d) for d in Department.objects.all()}
    counts: dict[int, int] = {}
    for owner in Attachment.objects.filter(type="C", inline=0).values_list("object_id", flat=True):
        counts[owner] = counts.get(owner, 0) + 1
    sort = {"title": lambda c: c.title.lower(), "status": lambda c: c.isenabled,
            "department": lambda c: names.get(c.dept_id, "").lower(), "updated": lambda c: c.updated}[key]
    found.sort(key=sort, reverse=ordering.startswith("-"))
    return [{"id": c.pk, "title": c.title, "enabled": bool(c.isenabled),
             "department": names.get(c.dept_id, "") if c.dept_id else "All Departments",
             "files": counts.get(c.pk, 0), "updated": stamp(c.updated, staff)} for c in found]


def _as_html(text: str) -> str:
    """Older responses are plain text: keep their line breaks."""
    return text if text != strip_tags(text) else escape(text).replace("\n", "<br>\n")


def form(staff, pk: int | None) -> dict:
    mine = managed_departments(staff)
    out: dict = {"departments": [{"id": d.pk, "name": content_i18n.dept_name(d)} for d in Department.objects.filter(pk__in=mine).order_by("name")],
                 "values": None}
    if pk:
        canned = find(staff, pk)
        out["values"] = {
            "id": canned.pk, "title": canned.title, "notes": canned.notes or "", "enabled": bool(canned.isenabled),
            "department": canned.dept_id or None,
            "response": kb_files.viewable(_as_html(canned.response), kb_files.CANNED, canned.pk, base(canned.pk)),
            "files": kb_files.listed(kb_files.CANNED, canned.pk, base(canned.pk)),
        }
    return out


@transaction.atomic
def save(staff, canned: CannedResponse | None, data: dict) -> CannedResponse:
    new = canned is None
    now = timezone.now()
    if new:
        canned = CannedResponse(dept=None, isenabled=1, title="", response="", notes="", lang="en_US", created=now)
    if "department" in data:
        dept_id = data["department"]
        if not can_manage_dept(staff, dept_id):
            raise Problem(403, "forbidden", "Action denied. Contact admin for access")
        canned.dept = Department.objects.filter(pk=dept_id).first() if dept_id else None
    if new or "title" in data:
        title = strip_tags(data.get("title") or "").strip()
        if len(title) < 3:
            raise invalid("title", "Title is too short. 3 chars minimum" if title else "Title required")
        if len(title) > 255:
            raise invalid("title", "Title is too long")
        if CannedResponse.objects.filter(title__iexact=title).exclude(pk=canned.pk).exists():
            raise invalid("title", "Title already exists")
        canned.title = title
    if new or "response" in data:
        text = data.get("response") or ""
        canned.response = (richtext.clean(text) if new
                           else kb_files.stored(text, kb_files.CANNED, canned.pk, base(canned.pk)))
        if richtext.is_blank(canned.response) and "<img" not in canned.response:
            raise invalid("response", "Response text is required")
    if "enabled" in data:
        canned.isenabled = int(data["enabled"])
    if "notes" in data:
        canned.notes = richtext.clean(data["notes"] or "")
    canned.updated = now
    canned.save()
    if {"response", "new_files", "keep_files"} & set(data):
        kb_files.save(kb_files.CANNED, canned.pk, [canned.response], data.get("new_files") or [], data.get("keep_files"))
    return canned


def used_by_filter(pk: int) -> bool:
    for text in FilterAction.objects.filter(type="canned").values_list("configuration", flat=True):
        try:
            if int(json.loads(text or "{}").get("canned_id") or 0) == pk:
                return True
        except (ValueError, TypeError, AttributeError):
            continue
    return False


@transaction.atomic
def delete(canned: CannedResponse) -> None:
    if used_by_filter(canned.pk):
        raise Problem(409, "in-use", "A ticket filter uses this canned response")
    kb_files.delete(kb_files.CANNED, canned.pk)
    canned.delete()


def set_enabled(canned: CannedResponse, enabled: bool) -> None:
    canned.isenabled, canned.updated = int(enabled), timezone.now()
    canned.save()
