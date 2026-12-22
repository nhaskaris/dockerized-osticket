import pytest

from osticket.models import Config, Department, Role, Staff, StaffDeptAccess, Team, TeamMember
from tests import factories as f
from tests.test_api_ticket_more import login, role

pytestmark = pytest.mark.django_db


@pytest.fixture
def w():
    support = f.dept("Support")
    Department.objects.update(flags=4)
    Config.objects.create(namespace="core", key="default_dept_id", value=str(support.pk), updated=f.NOW)
    agent_role = role({"ticket.reply": 1})
    boss = f.staff("boss", support, role=agent_role, isadmin=True)
    bob = f.staff("bob", support, role=agent_role)
    return dict(support=support, boss=boss, bob=bob, role=agent_role, c=login(boss))


@pytest.mark.parametrize("path", ["teams", "roles", "departments/form", "departments?view=admin"])
def test_admin_screens_are_for_administrators(w, path):
    assert login(w["bob"]).get(f"/api/v1/{path}").status_code == 403
    assert w["c"].get(f"/api/v1/{path}").status_code == 200


def test_everyone_still_gets_the_department_choices(w):
    assert login(w["bob"]).get("/api/v1/departments").json()["results"][0]["name"] == "Support"


def test_teams_keep_their_members(w):
    c, bob = w["c"], w["bob"]
    r = c.post("/api/v1/teams", {"name": "Night", "lead": bob.pk, "members": [{"id": bob.pk, "alerts": True}]}, format="json")
    assert r.status_code == 201, r.content
    pk = r.json()["values"]["id"]
    assert r.json()["values"]["members"][0]["alerts"] is True
    assert c.post("/api/v1/teams", {"name": "night"}, format="json").status_code == 422
    assert c.patch(f"/api/v1/teams/{pk}", {"members": [{"id": 999}]}, format="json").status_code == 422
    assert c.post("/api/v1/teams/bulk", {"ids": [pk], "action": "disable"}, format="json").json()["done"] == [pk]
    assert c.get("/api/v1/teams").json()["results"][0]["active"] is False
    t = f.ticket("x", w["support"], team=Team.objects.get())
    assert c.post("/api/v1/teams/bulk", {"ids": [pk], "action": "delete"}, format="json").json()["done"] == [pk]
    t.refresh_from_db()
    assert t.team_id is None and not TeamMember.objects.exists()


def test_roles_need_known_permissions_and_stay_while_used(w):
    c = w["c"]
    assert c.post("/api/v1/roles", {"name": "Empty", "permissions": []}, format="json").status_code == 422
    assert c.post("/api/v1/roles", {"name": "Bad", "permissions": ["user.delete"]}, format="json").status_code == 422
    r = c.post("/api/v1/roles", {"name": "Closer", "permissions": ["ticket.close", "task.close"]}, format="json")
    assert r.status_code == 201, r.content
    pk = r.json()["values"]["id"]
    assert r.json()["values"]["permissions"] == ["ticket.close", "task.close"]
    r = c.post("/api/v1/roles/bulk", {"ids": [pk, w["role"].pk], "action": "delete"}, format="json").json()
    assert r["done"] == [pk] and r["failed"][0]["id"] == w["role"].pk
    assert Role.objects.count() == 1


def test_departments_members_paths_and_removal(w):
    c, bob = w["c"], w["bob"]
    top = c.post("/api/v1/departments", {"name": "Sales", "members": [{"id": bob.pk, "role": w["role"].pk, "alerts": True}]},
                 format="json")
    assert top.status_code == 201, top.content
    top = top.json()["values"]["id"]
    assert StaffDeptAccess.objects.get().flags == 1
    child = c.post("/api/v1/departments", {"name": "Export", "parent": top}, format="json").json()["values"]["id"]
    assert Department.objects.get(pk=child).path == f"/{top}/{child}/"
    assert c.patch(f"/api/v1/departments/{top}", {"parent": child}, format="json").status_code == 422
    assert c.get("/api/v1/departments?view=admin").json()["results"][1]["name"] == "Sales / Export"
    out = c.get(f"/api/v1/departments/export?id={top}").content.decode("utf-8-sig")
    assert "Extended" in out
    default = w["support"].pk
    r = c.post("/api/v1/departments/bulk", {"ids": [default], "action": "delete"}, format="json").json()
    assert r["failed"][0]["id"] == default
    t = f.ticket("x", Department.objects.get(pk=child))
    assert c.post("/api/v1/departments/bulk", {"ids": [child], "action": "delete"}, format="json").json()["done"] == [child]
    t.refresh_from_db()
    assert t.dept_id == default
    assert c.patch(f"/api/v1/departments/{default}", {"members": [{"id": bob.pk, "role": 999}]}, format="json").status_code == 422
    other = role({"ticket.close": 1})
    r = c.patch(f"/api/v1/departments/{default}",
                {"members": [{"id": bob.pk, "role": other.pk}, {"id": w["boss"].pk, "role": w["role"].pk}]}, format="json")
    assert r.status_code == 200, r.content
    assert Staff.objects.get(pk=bob.pk).role_id == other.pk


def agent_fields(w, **extra):
    return {"firstname": "Eve", "lastname": "Lee", "email": "eve@example.org", "username": "eve", "department": w["support"].pk,
            "role": w["role"].pk, "password": "a-long-Passphrase-93!", **extra}


def test_only_administrators_manage_agents(w):
    c = login(w["bob"])
    assert c.get("/api/v1/agents").status_code == 403
    assert c.post("/api/v1/agents", agent_fields(w, admin=True), format="json").status_code == 403
    assert c.patch(f"/api/v1/agents/{w['bob'].pk}", {"admin": True}, format="json").status_code == 403
    assert c.put(f"/api/v1/agents/{w['boss'].pk}/password", {"password": "x" * 20}, format="json").status_code == 403
    assert not Staff.objects.get(pk=w["bob"].pk).isadmin


def test_an_agent_is_created_changed_and_removed(w):
    c = w["c"]
    r = c.post("/api/v1/agents", agent_fields(w), format="json")
    assert r.status_code == 201, r.content
    values = r.json()["values"]
    assert values["admin"] is False and "user.create" in values["permissions"] and "passwd" not in str(r.json())
    pk = values["id"]
    assert c.post("/api/v1/agents", agent_fields(w), format="json").status_code == 422
    r = c.patch(f"/api/v1/agents/{pk}", {"permissions": ["user.edit"], "vacation": True, "assign_use_primary_role": True},
                format="json")
    assert r.status_code == 200, r.content
    assert r.json()["values"]["permissions"] == ["user.edit"] and r.json()["values"]["assign_use_primary_role"]
    assert c.patch(f"/api/v1/agents/{pk}", {"permissions": ["ticket.delete"]}, format="json").status_code == 422
    other = f.dept("Other")
    Department.objects.update(flags=4)
    r = c.post("/api/v1/agents/bulk", {"ids": [pk], "action": "department", "department": other.pk, "role": w["role"].pk,
                                       "keep_access": True}, format="json")
    assert r.json()["done"] == [pk]
    assert StaffDeptAccess.objects.get(staff_id=pk).dept_id == w["support"].pk
    assert "eve" in c.get("/api/v1/agents/export").content.decode("utf-8-sig")
    assert c.post("/api/v1/agents/bulk", {"ids": [pk], "action": "delete"}, format="json").json()["done"] == [pk]
    assert not Staff.objects.filter(pk=pk).exists() and not StaffDeptAccess.objects.exists()


def test_the_only_administrator_stays(w):
    c, boss = w["c"], w["boss"].pk
    assert c.patch(f"/api/v1/agents/{boss}", {"admin": False}, format="json").status_code == 409
    assert c.patch(f"/api/v1/agents/{boss}", {"locked": True}, format="json").status_code == 409
    for action in ("disable", "delete"):
        r = c.post("/api/v1/agents/bulk", {"ids": [boss], "action": action}, format="json").json()
        assert r["done"] == [] and r["failed"][0]["id"] == boss
    agent = Staff.objects.get(pk=boss)
    assert agent.isadmin and agent.isactive


def test_setting_a_password_ends_the_agents_sessions(w):
    bob = login(w["bob"])
    assert bob.get("/api/v1/me").status_code == 200
    url = f"/api/v1/agents/{w['bob'].pk}/password"
    assert w["c"].put(url, {"password": "123"}, format="json").status_code == 422
    assert w["c"].put(url, {"password": "a-long-Passphrase-93!"}, format="json").status_code == 204
    assert bob.get("/api/v1/me").status_code in (401, 403)
    assert w["c"].put(f"/api/v1/agents/{w['boss'].pk}/password", {"password": "a-long-Passphrase-93!"},
                      format="json").status_code == 204
    assert w["c"].get("/api/v1/agents").status_code == 200
