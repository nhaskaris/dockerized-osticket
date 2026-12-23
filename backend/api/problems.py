from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

from .i18n import N_
from .i18n.current import tr

CONTENT_TYPE = "application/problem+json"
BASE = "https://osticket.invalid/problems/"  # an identifier, not a page; .invalid never resolves

TITLES = {
    400: N_("Bad request"),
    401: N_("Not signed in"),
    403: N_("Not allowed"),
    404: N_("Not found"),
    405: N_("Method not allowed"),
    409: N_("Conflict"),
    412: N_("Precondition failed"),
    415: N_("Unsupported media type"),
    422: N_("Validation failed"),
    429: N_("Too many requests"),
    503: N_("Service unavailable"),
}


class Problem(exceptions.APIException):
    def __init__(self, status_code: int, code: str, detail: str, **extra):
        super().__init__(detail=detail)
        self.status_code = status_code
        self.code = code
        self.extra = extra


CODE_TITLES = {
    "invalid-credentials": N_("Invalid credentials"),
    "too-many-attempts": N_("Too many failed sign-ins"),
    "sign-in-not-supported": N_("Sign-in method not supported yet"),
    "forbidden": N_("Not allowed"),
    "not-signed-in": N_("Not signed in"),
}


def body(status_code: int, code: str, detail: str, **extra) -> dict:
    title = CODE_TITLES.get(code) or TITLES.get(status_code, "Error")
    if errors := extra.get("errors"):
        extra["errors"] = {field: [tr(str(m)) for m in messages] if isinstance(messages, list) else messages
                           for field, messages in errors.items()}
    return {"type": BASE + code, "title": tr(title), "status": status_code,
            "detail": tr(detail), **extra}


def exception_handler(exc, context):
    if isinstance(exc, Problem):
        response = Response(body(exc.status_code, exc.code, str(exc.detail), **exc.extra), status=exc.status_code)
    else:
        response = drf_exception_handler(exc, context)
        if response is None:
            return None
        code = response.status_code
        if isinstance(exc, exceptions.ValidationError):
            errors = exc.detail if isinstance(exc.detail, dict) else {"non_field_errors": exc.detail}
            errors = {k: [str(m) for m in (v if isinstance(v, list) else [v])] for k, v in errors.items()}
            response.data = body(422, "validation", "Some fields are not valid", errors=errors)
            response.status_code = 422
        else:
            detail = response.data.get("detail", "") if isinstance(response.data, dict) else ""
            slug = {401: "not-signed-in", 403: "forbidden", 404: "not-found", 405: "method-not-allowed",
                    429: "throttled"}.get(code, "error")
            if isinstance(exc, exceptions.NotAuthenticated) and code == status.HTTP_403_FORBIDDEN:
                code, slug = 401, "not-signed-in"
            extra = {"retry_after": exc.wait} if isinstance(exc, exceptions.Throttled) and exc.wait else {}
            response.data = body(code, slug, str(detail), **extra)
            response.status_code = code
    response.content_type = CONTENT_TYPE  # DRF would otherwise label it application/json
    response["Cache-Control"] = "no-store"
    return response


def not_found(request, exception=None):
    from django.http import JsonResponse

    return JsonResponse(body(404, "not-found", "No such address"), status=404, content_type=CONTENT_TYPE)


def server_error(request):
    from django.http import JsonResponse

    return JsonResponse(body(500, "error", "Something went wrong"), status=500, content_type=CONTENT_TYPE)
