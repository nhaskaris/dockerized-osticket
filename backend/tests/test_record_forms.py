import json

import pytest

from osticket.models import Form, FormEntry, FormEntryValue, FormField
from tests import factories as f
from tests.test_mail import client

pytestmark = pytest.mark.django_db


@pytest.fixture
def setup():
    agent = f.staff("ann", f.dept("Support"), permissions=json.dumps({"user.dir": 1, "user.edit": 1}))
    user = f.end_user("Karen", "karen@example.org")
    main = Form.objects.create(type="U", flags=1, title="Contact", name="", created=f.NOW, updated=f.NOW)
    extra = Form.objects.create(type="G", flags=1, title="Hardware", name="", created=f.NOW, updated=f.NOW)
    field = FormField.objects.create(form=extra, flags=0x3301, type="text", label="Serial", name="serial", sort=1,
                                     created=f.NOW, updated=f.NOW)
    FormEntry.objects.create(form=main, object_id=user.pk, object_type="U", sort=1, created=f.NOW, updated=f.NOW)
    return agent, user, main, extra, field


def test_a_form_is_added_filled_in_and_removed(setup):
    agent, user, main, extra, field = setup
    api = client(agent)
    url = f"/api/v1/users/{user.pk}/forms"
    assert api.get(url).json()["available"] == [{"id": extra.pk, "title": "Hardware"}]
    assert api.put(url, {"forms": [main.pk, extra.pk]}, format="json").status_code == 200
    saved = api.patch(f"/api/v1/users/{user.pk}", {"values": {str(field.pk): "SN-1"}}, format="json")
    assert saved.status_code == 200, saved.content
    assert FormEntryValue.objects.get(field=field).value == "SN-1"
    assert api.put(url, {"forms": [extra.pk]}, format="json").status_code == 422
    assert api.put(url, {"forms": [main.pk]}, format="json").status_code == 200
    assert not FormEntryValue.objects.filter(field=field).exists()


def test_it_needs_the_permission(setup):
    agent, user, *_ = setup
    agent.permissions = "{}"
    agent.save()
    assert client(agent).get(f"/api/v1/users/{user.pk}/forms").status_code == 403
