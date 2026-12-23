"""The language of the request being answered: what the server's own messages are written in."""

import logging
from contextvars import ContextVar, copy_context

from django.utils import translation

from . import catalog
from .resolve import choose, for_request

log = logging.getLogger("api.i18n")
_state: ContextVar[dict | None] = ContextVar("request_language", default=None)


def state() -> dict | None:
    """What is remembered for the request being answered ("request", and whatever a caller adds); None outside one."""
    return _state.get()


def activate(request, preferred: str = "") -> None:
    """Django's and DRF's own messages ("This field is required.") follow the language of the request. `preferred` is
    the signed-in agent's, who is not on the request yet while being authenticated."""
    code = choose(request.GET.get("lang", ""), preferred, for_request(request)) if preferred else for_request(request)
    translation.activate(translation.to_language(code.replace("-", "_")))


class LanguageMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        token = _state.set({"request": request})
        try:
            if request.path_info.startswith("/api/v1/"):
                activate(request)
            return self.get_response(request)
        finally:
            translation.deactivate()
            _state.reset(token)


def keep(items):
    """A streamed response is written after the request has ended: its rows are still made in the request's language."""
    context, rows, end = copy_context(), iter(items), object()
    return iter(lambda: context.run(next, rows, end), end)


def tr(text: str) -> str:
    """A fixed message in the language of the request; as it is without a translation or outside a request."""
    current = _state.get()
    if current is None or not text:
        return text
    try:
        language = for_request(current["request"])
        if language.lower().startswith("en") or (found := catalog.find(language)) is None:
            return text
        return catalog.words(found).get(text, text)
    except Exception:  # noqa: BLE001 - an error message must still go out when its translation cannot be looked up
        log.warning("could not translate a message", exc_info=True)
        return text


def say(template: str, *values) -> str:
    """A message built from values: the template is translated, then each %s takes the next value."""
    parts = tr(template).split("%s")
    if len(parts) != len(values) + 1:
        parts = template.split("%s")
    return parts[0] + "".join(f"{value}{part}" for value, part in zip(values, parts[1:], strict=True))
