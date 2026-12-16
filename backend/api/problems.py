"""Errors as RFC 9457 problem details (application/problem+json), for every failure, including CSRF and 404s."""

from rest_framework import exceptions, status
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

CONTENT_TYPE = "application/problem+json"
BASE = "https://osticket.invalid/problems/"  # an identifier, not a page; .invalid never resolves

TITLES = {
    400: "Bad request",
    401: "Not signed in",
    403: "Not allowed",
    404: "Not found",
    405: "Method not allowed",
    409: "Conflict",
    412: "Precondition failed",
    415: "Unsupported media type",
    422: "Validation failed",
    429: "Too many requests",
    503: "Service unavailable",
}


class Problem(exceptions.APIException):
    """Raise from a view: Problem(401, "invalid-credentials", "The user name or the password is wrong")."""

    def __init__(self, status_code: int, code: str, detail: str, **extra):
        super().__init__(detail=detail)
        self.status_code = status_code
        self.code = code
        self.extra = extra


# titles that say more than the status does
CODE_TITLES = {
    "invalid-credentials": "Invalid credentials",
    "too-many-attempts": "Too many failed sign-ins",
    "sign-in-not-supported": "Sign-in method not supported yet",
    "forbidden": "Not allowed",
    "not-signed-in": "Not signed in",
}


def body(status_code: int, code: str, detail: str, **extra) -> dict:
    title = CODE_TITLES.get(code) or TITLES.get(status_code, "Error")
    return {"type": BASE + code, "title": title, "status": status_code,
            "detail": detail, **extra}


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
