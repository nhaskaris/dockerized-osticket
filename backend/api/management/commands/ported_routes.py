import re
from pathlib import Path

import yaml
from django.core.management.base import BaseCommand
from django.urls import Resolver404, resolve

BACKEND = Path(__file__).resolve().parents[3]
MAP = BACKEND / "legacy" / "rest-map.yaml"
PORTED = BACKEND / "legacy" / "ported.yaml"
ENTRY = re.compile(r"^(GET|POST|PUT|PATCH|DELETE) (/api/v1\S*)")
HEADER = """# Which PHP routes (legacy/rest-map.yaml keys) already exist in Django. GENERATED from api/urls.py by
#   python manage.py ported_routes --write
# and checked by tests/test_rest_map.py, so it cannot drift. A route marked `ported` is done: do not read its PHP again,
# the behaviour is in the module named in `where`. `react` and `php` are filled in by hand later: `moved` once the React
# screen calls /api/v1 instead of app-api.php, `removed` once the PHP handler is deleted (commands keep them).
"""


def where_of(entry: str) -> tuple[bool, str]:
    verb, path = ENTRY.match(entry).groups()
    path = re.sub(r"\{[A-Za-z]+\}", "1", path)
    try:
        match = resolve(path)
    except Resolver404:
        return False, ""
    view = match.func
    cls = getattr(view, "view_class", None)
    if cls is None or not hasattr(cls, verb.lower()):
        return False, ""
    return True, f"{cls.__module__.replace('.', '/')}.py: {cls.__name__}"


def status() -> dict:
    """key -> {status, where} for every route of the map; retired ones are `retired`."""
    mapping = yaml.safe_load(MAP.read_text(encoding="utf-8"))
    out = {}
    for key, value in mapping.items():
        if value.startswith("retire:"):
            out[key] = {"status": "retired"}
            continue
        found = [where_of(e.strip()) for e in value.split(";")]
        done = [w for ok, w in found if ok]
        state = "ported" if len(done) == len(found) else "partial" if done else "todo"
        out[key] = {"status": state, **({"where": "; ".join(dict.fromkeys(done))} if done else {})}
    return out


def render(new: dict, old: dict) -> str:
    lines = [HEADER]
    for key, info in new.items():
        extra = {k: v for k, v in (old.get(key) or {}).items() if k in ("react", "php")}
        lines.append(f"{key}: {yaml.safe_dump({**info, **extra}, default_flow_style=True, width=1000).strip()}")
    return "\n".join(lines) + "\n"


class Command(BaseCommand):
    help = "Show how many PHP routes are ported; with --write refresh legacy/ported.yaml."

    def add_arguments(self, parser):
        parser.add_argument("--write", action="store_true")
        parser.add_argument("--todo", action="store_true", help="list the routes still to do")

    def handle(self, *args, write: bool, todo: bool, **options):
        new = status()
        old = yaml.safe_load(PORTED.read_text(encoding="utf-8")) if PORTED.exists() else {}
        counts: dict[str, int] = {}
        for info in new.values():
            counts[info["status"]] = counts.get(info["status"], 0) + 1
        self.stdout.write(", ".join(f"{n} {s}" for s, n in sorted(counts.items())))
        if todo:
            for key, info in new.items():
                if info["status"] in ("todo", "partial"):
                    self.stdout.write(f"  {info['status']:8} {key}")
        if write:
            PORTED.write_text(render(new, old or {}), encoding="utf-8")
            self.stdout.write(f"wrote {PORTED.name}")
