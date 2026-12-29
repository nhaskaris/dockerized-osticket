from django.test import Client
from rest_framework.test import APIClient

from tests import factories as f
from tests.test_api_tickets import login

URL = "/api/v1/auth/sessions/current"


def test_post_can_stand_for_delete(db):
    assert Client().post(URL, HTTP_X_HTTP_METHOD_OVERRIDE="DELETE").status_code == 204
    assert Client().post(URL).status_code == 405


def test_only_post_is_overridden(db):
    assert Client().get(URL, HTTP_X_HTTP_METHOD_OVERRIDE="DELETE").status_code == 405


def test_an_agent_signs_out_through_post(db):
    agent = login(f.staff("ann", f.dept("Support")))
    agent.credentials(HTTP_X_CSRFTOKEN=agent.cookies["csrftoken"].value)  # signing in changed it
    assert agent.post(URL, HTTP_X_HTTP_METHOD_OVERRIDE="DELETE").status_code == 204
    assert agent.get("/api/v1/me").status_code == 401


def test_the_csrf_token_is_still_needed(db):
    signed_in = login(f.staff("ann", f.dept("Support")))
    bare = APIClient(enforce_csrf_checks=True)
    bare.cookies = signed_in.cookies
    assert bare.post(URL, HTTP_X_HTTP_METHOD_OVERRIDE="DELETE").status_code == 403
    assert signed_in.get("/api/v1/me").status_code == 200
