import pytest

from api.mail import intake
from osticket.models import (
    Config,
    Department,
    EmailTemplate,
    Event,
    Form,
    FormEntryValue,
    FormField,
    StaffDeptAccess,
    Task,
    TaskCdata,
    Thread,
    ThreadEntry,
    ThreadEvent,
)
from tests import factories as f
from tests.test_api_ticket_more import login, role, with_thread
from tests.test_mail import mailworld  # noqa: F401
from tests.test_mail_intake import raw

pytestmark = pytest.mark.django_db

ALL = {p: 1 for p in ("task.create", "task.edit", "task.assign", "task.transfer", "task.reply", "task.close", "task.delete")}


def base_data():
    for name in ("created", "closed", "reopened", "assigned", "edited", "transferred", "deleted"):
        Event.objects.get_or_create(name=name)
    form = Form.objects.create(type="A", flags=0, title="Task Details", name="", created=f.NOW, updated=f.NOW)
    title = FormField.objects.create(form=form, type="text", label="Title", name="title", flags=0x13000 | 0x4000,
                                     sort=1, configuration="{}", created=f.NOW, updated=f.NOW)
    FormField.objects.create(form=form, type="thread", label="Description", name="description", flags=0x3000, sort=2,
                             configuration="{}", created=f.NOW, updated=f.NOW)
    return title


@pytest.fixture
def w():
    title = base_data()
    support, sales = f.dept("Support"), f.dept("Sales")
    Department.objects.update(flags=4)  # departments must be active to take tasks
    support.flags = sales.flags = 4
    ann = f.staff("ann", support, role=role(ALL))
    StaffDeptAccess.objects.create(staff=ann, dept=sales, role=ann.role, flags=0)
    viewer = f.staff("viewer", support, role=role({}))
    outsider = f.staff("out", f.dept("Elsewhere"), role=role(ALL))
    ticket = f.ticket("Printer", support, status_=f.status("Open"), user=f.end_user())
    with_thread(ticket)
    f.status("Closed", "closed")
    return dict(ann=ann, viewer=viewer, outsider=outsider, support=support, sales=sales, ticket=ticket, title=title,
                team=f.team("Night", [ann]))


def make(client, w, **kw):
    body = {"title": "Order toner", "description": "Two black", "department": w["support"].pk, **kw}
    r = client.post("/api/v1/tasks", body, format="json")
    return r


def test_create_lists_and_shows_a_task_on_a_ticket(w):
    c = login(w["ann"])
    r = make(c, w, ticket=w["ticket"].pk, assignee={"staff": w["ann"].pk})
    assert r.status_code == 201, r.content
    task = r.json()
    assert task["open"] and task["mine"] and task["title"] == "Order toner" and task["ticket"]["id"] == w["ticket"].pk
    assert [e["type"] for e in task["thread"]["entries"]][0] == "message" and task["number"]
    assert Thread.objects.get(object_type="A").object_id == task["id"]
    listing = c.get("/api/v1/tasks").json()
    assert listing["count"] == 1 and listing["stats"] == {"open": 1, "assigned": 1, "overdue": 0, "closed": 0}
    assert c.get("/api/v1/tasks?q=toner").json()["count"] == 1
    assert c.get("/api/v1/tasks?q=nothing").json()["count"] == 0
    assert c.get(f"/api/v1/tasks?queue=closed&q={task['number']}").json()["queue"] == ""
    for ordering in ("created", "-updated", "due", "-closed", "number", "title", "-department"):
        assert c.get(f"/api/v1/tasks?ordering={ordering}").status_code == 200, ordering
    assert "Order toner" in c.get("/api/v1/tasks/export").content.decode()


def test_create_checks_the_input_and_the_permission(w):
    c = login(w["ann"])
    r = make(c, w, title=" ", description="", department=999, due="2001-01-01T00:00:00Z")
    assert r.status_code == 422 and set(r.json()["errors"]) == {"title", "description", "department", "duedate"}
    assert make(login(w["viewer"]), w).status_code == 403
    assert not Task.objects.exists()


def test_visibility_and_permissions(w):
    task = make(login(w["ann"]), w).json()
    assert login(w["outsider"]).get(f"/api/v1/tasks/{task['id']}").status_code == 404
    viewer = login(w["viewer"])
    assert viewer.get(f"/api/v1/tasks/{task['id']}").json()["can"]["close"] is False
    for response in (viewer.patch(f"/api/v1/tasks/{task['id']}", {"status": "closed"}, format="json"),
                     viewer.delete(f"/api/v1/tasks/{task['id']}"),
                     viewer.post(f"/api/v1/tasks/{task['id']}/entries", {"type": "response", "body": "x"}, format="json")):
        assert response.status_code == 403, response.content
    assert viewer.post(f"/api/v1/tasks/{task['id']}/entries", {"type": "note", "body": "seen"}, format="json").status_code == 201


def test_close_and_reopen_note_the_ticket(w):
    c = login(w["ann"])
    task = make(c, w, ticket=w["ticket"].pk).json()
    url = f"/api/v1/tasks/{task['id']}"
    r = c.patch(url, {"status": "closed", "comments": "done"}, format="json")
    assert r.status_code == 200 and not r.json()["open"] and r.json()["closed"]
    assert c.patch(url, {"status": "closed"}, format="json").status_code == 422
    r = c.patch(url, {"status": "open"}, format="json")
    assert r.json()["open"] and r.json()["closed"] is None
    titles = list(ThreadEntry.objects.filter(thread__object_type="T", type="N").values_list("title", flat=True))
    assert titles == [f"Task {task['number']} Closed", f"Task {task['number']} Reopened"]
    assert ThreadEvent.objects.get(event__name="closed", thread__object_type="A").annulled == 1


def test_entries_can_change_the_status(w):
    c = login(w["ann"])
    task = make(c, w).json()
    url = f"/api/v1/tasks/{task['id']}/entries"
    assert c.post(url, {"type": "response", "body": " "}, format="json").status_code == 422
    r = c.post(url, {"type": "response", "body": "Ordered <b>", "status": "closed"}, format="json")
    assert r.status_code == 201 and not r.json()["task"]["open"]
    assert r.json()["entry"]["type"] == "response" and "&lt;b&gt;" in r.json()["entry"]["body"]


def test_assign_claim_and_transfer(w):
    c = login(w["ann"])
    task = make(c, w).json()
    url = f"/api/v1/tasks/{task['id']}"
    r = c.patch(url, {"claim": True}, format="json")
    assert r.status_code == 200 and r.json()["mine"], r.content
    assert c.patch(url, {"claim": True}, format="json").status_code == 422
    assert c.patch(url, {"assignee": {"staff": w["ann"].pk}}, format="json").status_code == 422
    r = c.patch(url, {"assignee": {"team": w["team"].pk}, "comments": "night"}, format="json")
    assert r.json()["assignee"] == "A Agent/Night" or r.json()["team"]["name"] == "Night", r.content
    assert c.post(f"{url}/transfer", {"department": w["support"].pk}, format="json").status_code == 422
    r = c.post(f"{url}/transfer", {"department": w["sales"].pk, "comments": "theirs"}, format="json")
    assert r.json()["department"]["name"] == "Sales", r.content
    assert [e.data for e in ThreadEvent.objects.filter(event__name="transferred")] == ['{"dept":"Sales"}']
    assert ThreadEntry.objects.filter(title="Task transferred from Support to Sales").exists()


def test_fields_edit_the_title(w):
    c = login(w["ann"])
    task = make(c, w).json()
    url = f"/api/v1/tasks/{task['id']}/fields"
    key = str(w["title"].pk)
    assert [x["key"] for x in c.get(url).json()["groups"][0]["fields"]] == [key]
    r = c.patch(url, {"values": {key: "Order paper"}, "note": "changed"}, format="json")
    assert r.status_code == 200 and r.json()["task"]["title"] == "Order paper", r.content
    assert TaskCdata.objects.get(task_id=task["id"]).title == "Order paper"
    assert FormEntryValue.objects.get(field=w["title"]).value == "Order paper"
    assert c.patch(url, {"values": {"999": "x"}}, format="json").status_code == 422
    assert c.patch(url, {"values": {key: ""}}, format="json").status_code == 422


def test_bulk_delete_and_print(w):
    c = login(w["ann"])
    first, second = make(c, w).json(), make(c, w, title="Second").json()
    r = c.get(f"/api/v1/tasks/{first['id']}/print?psize=A4")
    assert r.status_code == 200 and r.content.startswith(b"%PDF")
    ids = [first["id"], second["id"], 999]
    r = c.post("/api/v1/tasks/bulk", {"ids": ids, "action": "assign", "assignee": {"staff": w["ann"].pk}}, format="json")
    assert r.json() == {"done": 2, "failed": 1}, r.content
    assert c.post("/api/v1/tasks/bulk", {"ids": ids, "action": "transfer"}, format="json").status_code == 422
    assert login(w["viewer"]).post("/api/v1/tasks/bulk", {"ids": ids, "action": "delete"}, format="json").status_code == 403
    assert c.delete(f"/api/v1/tasks/{first['id']}", {"comments": "dup"}, format="json").status_code == 204
    assert c.post("/api/v1/tasks/bulk", {"ids": [second["id"]], "action": "delete"}, format="json").json()["done"] == 1
    assert not Task.objects.exists() and not Thread.objects.filter(object_type="A").exists()
    assert not FormEntryValue.objects.exists()


def test_alerts_and_a_reply_by_mail(mailworld, django_capture_on_commit_callbacks, settings):  # noqa: F811
    settings.OST_MAIL_ENABLED = True
    base_data()
    support = mailworld["support"]
    support.flags = 4
    support.save()
    ann = mailworld["ann"]
    ann.role.permissions = '{"task.create": 1, "task.assign": 1, "task.reply": 1}'
    ann.role.save()
    zed = f.staff("zed", support, role=role({}), email="zed@example.com")
    group = EmailTemplate.objects.first().tpl
    for code in ("task.alert", "task.assignment.alert", "task.activity.alert"):
        EmailTemplate.objects.create(tpl=group, code_name=code, subject=f"{code} %{{task.number}}",
                                     body="%{recipient.name.first} %{task.staff_link} %{comments} %{message}",
                                     created=f.NOW, updated=f.NOW)
    for key in ("task_alert_active", "task_alert_dept_members", "task_assignment_alert_active",
                "task_assignment_alert_staff", "task_activity_alert_active", "task_activity_alert_assigned"):
        Config.objects.create(namespace="core", key=key, value="1", updated=f.NOW)
    sent = mailworld["sent"]
    c = login(ann)
    task = c.post("/api/v1/tasks", {"title": "T", "description": "D", "department": support.pk,
                                    "assignee": {"staff": zed.pk}}, format="json").json()
    subjects = [m["Subject"] for m, _, _ in sent]
    assert f"task.alert {task['number']}" in subjects and f"task.assignment.alert {task['number']}" in subjects
    sent.clear()
    c.post(f"/api/v1/tasks/{task['id']}/entries", {"type": "note", "body": "look"}, format="json")
    (message, recipients, _), = sent
    assert recipients == ["zed@example.com"]
    mid = message["Message-ID"]
    with django_capture_on_commit_callbacks(execute=True):
        result = intake.process(raw("zed@example.com", "Re: task", "on it", "<t1@client.test>", In_Reply_To=mid), None)
    assert result.kind == "note" and result.ticket is None
    assert ThreadEntry.objects.filter(thread__object_type="A", source="Email", staff=zed).exists()
