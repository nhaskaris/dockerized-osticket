import pytest

from api import filters
from api.admin_filters import match_fields
from api.problems import Problem
from osticket.models import Form, FormField
from tests import factories as f
from tests.test_filters_org_close import new_filter

pytestmark = pytest.mark.django_db


@pytest.fixture
def university_only():
    """Reject addresses outside hua.gr, except on help topic 24."""
    form = Form.objects.create(type="U", flags=1, title="Contact", instructions="", name="", notes="", created=f.NOW, updated=f.NOW)
    email = FormField.objects.create(form=form, flags=0, type="text", label="Email", name="email", configuration="", sort=1,
                                     hint="", created=f.NOW, updated=f.NOW)
    new_filter("hua only", [(f"field.{email.pk}", "dn_contain", "hua.gr"), ("topicId", "not_equal", "24")],
               [("reject", {})], target="Any", all=1)


def check(address, topic, target="Web"):
    filters.evaluate({"name": "A", "email": address, "subject": "s", "body": "b"}, address, target=target, topic_id=topic)


@pytest.mark.parametrize("target", ["Web", "Email", "API"])
def test_a_rule_on_the_email_field_and_the_topic_sees_their_values(university_only, target):
    check("someone@hua.gr", 1, target)
    check("outsider@example.org", 24, target)
    with pytest.raises(Problem):
        check("outsider@example.org", 1, target)


def test_the_help_topic_can_be_chosen_in_the_filter_editor(db):
    assert "topicId" in match_fields()
