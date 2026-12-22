"""What every portal (end user) view shares: no agent sign-in, the offline switch, who the visitor is."""

from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from rest_framework.permissions import AllowAny
from rest_framework.views import APIView

from osticket.models import Config, User

from .problems import Problem
from .translations import choose_language


def core(key: str, default: str = "") -> str:
    value = Config.objects.filter(namespace="core", key=key).values_list("value", flat=True).first()
    return default if value is None else value


def switched_on(key: str, default: str = "0") -> bool:
    return core(key, default) not in ("", "0")


def visitor(request) -> User | None:
    """The signed-in end user. Portal sign-in is not ported yet, so every visitor is a guest."""
    return None


def language(request) -> str:
    return choose_language(request, None)


def online() -> bool:
    return switched_on("isonline", "1")


@method_decorator(never_cache, name="dispatch")
class PortalView(APIView):
    authentication_classes: list = []
    permission_classes = [AllowAny]
    offline_ok = False

    def initial(self, request, *args, **kwargs):
        super().initial(request, *args, **kwargs)
        if not self.offline_ok and not online():
            raise Problem(503, "offline", "The help desk is offline")
