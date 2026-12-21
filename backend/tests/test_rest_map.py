"""legacy/rest-map.yaml: every PHP route has a place in the new REST API, and the paths follow docs/rest-api.md."""

import re
from pathlib import Path

import yaml

BACKEND = Path(__file__).resolve().parents[1]
MAP = yaml.safe_load((BACKEND / "legacy" / "rest-map.yaml").read_text(encoding="utf-8"))
LEGACY = yaml.safe_load((BACKEND / "legacy" / "legacy-api.yaml").read_text(encoding="utf-8"))

# verbs that belong to HTTP, not to a path
FORBIDDEN_SEGMENTS = {"save", "list", "mass", "act", "add", "get", "set", "delete", "create", "update", "new"}
ENTRY = re.compile(r"^(GET|POST|PUT|PATCH|DELETE) (/api/v1(?:/(?:[a-z0-9-]+|\{[A-Za-z]+\}))+)(?: \(([^)]*)\))?$")


def entries(value):
    return [part.strip() for part in value.split(";")]


def test_every_legacy_route_has_a_place():
    legacy = set()
    for path in LEGACY["paths"]:
        _api, family, name = path.strip("/").split("/")
        legacy.add(f"{family}:{name}")
    assert not sorted(legacy - set(MAP)), f"no place for: {sorted(legacy - set(MAP))}"
    assert not sorted(set(MAP) - legacy), f"not an existing route: {sorted(set(MAP) - legacy)}"


def test_entries_are_retired_with_a_reason_or_a_verb_and_a_path():
    for route, value in MAP.items():
        if value.startswith("retire:"):
            assert len(value) > len("retire: ") + 10, f"{route}: say why"
            continue
        for entry in entries(value):
            assert ENTRY.match(entry), f"{route}: not 'VERB /api/v1/path': {entry!r}"


def test_paths_are_nouns_in_kebab_case():
    for route, value in MAP.items():
        if value.startswith("retire:"):
            continue
        for entry in entries(value):
            path = ENTRY.match(entry).group(2)
            for seg in path.split("/")[3:]:
                if seg.startswith("{"):
                    continue
                assert seg not in FORBIDDEN_SEGMENTS, f"{route}: verb in path {path}"


def test_portal_routes_stay_in_the_portal_namespace_and_the_rest_do_not():
    for route, value in MAP.items():
        if value.startswith("retire:"):
            continue
        family = route.split(":")[0]
        for entry in entries(value):
            path = ENTRY.match(entry).group(2)
            in_portal = path.startswith("/api/v1/portal")
            assert in_portal == (family == "portal"), f"{route}: {path}"


def test_reading_routes_map_to_get_and_writing_routes_do_not():
    for route, value in MAP.items():
        if value.startswith("retire:"):
            continue
        family, name = route.split(":")
        op = next(iter(LEGACY["paths"][f"/api/{family}/{name}"]))
        verbs = {ENTRY.match(e).group(1) for e in entries(value)}
        if op == "get":
            assert verbs <= {"GET"}, f"{route}: a PHP read answered with {verbs}"
        else:
            assert verbs - {"GET"}, f"{route}: a PHP write mapped to GET only"


def test_ported_yaml_matches_the_routes_that_exist():
    """legacy/ported.yaml is generated (manage.py ported_routes --write); a route added without refreshing it fails here."""
    from api.management.commands.ported_routes import PORTED, status

    recorded = yaml.safe_load(PORTED.read_text(encoding="utf-8"))
    current = status()
    assert set(recorded) == set(MAP)
    stale = [k for k in MAP if {x: recorded[k][x] for x in ("status", "where") if x in recorded[k]} != current[k]]
    assert not stale, f"run: python manage.py ported_routes --write ({stale[:5]}...)"
    for key, info in recorded.items():
        if info.get("php") == "removed":
            assert info["status"] == "ported" and info.get("react") == "moved", f"{key}: remove PHP only after the screen moved"
