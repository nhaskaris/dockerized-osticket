import pytest

from api import richtext
from osticket.models import Config
from tests import factories as f

pytestmark = pytest.mark.django_db


def test_videos_are_kept_only_from_the_allowed_sites():
    Config.objects.create(namespace="core", key="embedded_domain_whitelist", value="youtube.com, vimeo.com", updated=f.NOW)
    kept = '<iframe src="https://www.youtube.com/embed/x" allowfullscreen=""></iframe>'
    assert richtext.clean(kept) == kept
    for src in ("https://evil.test/?youtube.com/", "https://youtube.com.evil.test/", "https://youtube.com@evil.test/",
                "javascript:alert(1)"):
        assert "iframe" not in richtext.clean(f'<iframe src="{src}" srcdoc="x"></iframe>'), src
    assert richtext.clean('<iframe src="//vimeo.com/1"><b>x</b></iframe>') == '<iframe src="//vimeo.com/1"></iframe>'
    assert not richtext.is_blank(kept)


def test_without_allowed_sites_every_frame_is_removed():
    assert richtext.clean('<p>v</p><iframe src="https://www.youtube.com/embed/x"></iframe>') == "<p>v</p>"
