"""The inventory of today's PHP API (legacy/legacy-api.yaml) against the code it describes: the PHP routes, and the
routes the React
screens call. It fails when a route is added, renamed or removed on either side without the contract following."""

import importlib.util
from pathlib import Path

import pytest
import yaml

BACKEND = Path(__file__).resolve().parents[1]
SPEC = BACKEND / "legacy" / "legacy-api.yaml"

spec_module = importlib.util.spec_from_file_location("extract_routes", BACKEND / "tools" / "extract_routes.py")
extract = importlib.util.module_from_spec(spec_module)
spec_module.loader.exec_module(extract)

pytestmark = pytest.mark.skipif(
    not (extract.UPLOAD / "scp" / "app-api.php").exists(), reason="the PHP sources are not in this checkout"
)


@pytest.fixture(scope="module")
def spec():
    return yaml.safe_load(SPEC.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def php_routes():
    found = set()
    for family, (_url, files) in extract.FAMILIES.items():
        for f in files:
            text = (extract.UPLOAD / f).read_text(encoding="utf-8")
            found |= {(family, name) for name in extract.route_names(text)}
    return found


def spec_routes(spec):
    out = set()
    for path in spec["paths"]:
        _api, family, name = path.strip("/").split("/")
        out.add((family, name))
    return out


def test_spec_is_valid_openapi():
    from openapi_spec_validator import validate

    validate(yaml.safe_load(SPEC.read_text(encoding="utf-8")))


def test_every_php_route_is_in_the_contract(spec, php_routes):
    missing = sorted(php_routes - spec_routes(spec))
    assert not missing, f"routes in the PHP code but not in legacy-api.yaml: {missing}"


def test_the_contract_invents_no_routes(spec, php_routes):
    invented = sorted(spec_routes(spec) - php_routes)
    assert not invented, f"routes in legacy-api.yaml that no PHP code answers: {invented}"


def test_every_route_the_frontend_calls_is_in_the_contract(spec):
    called = extract.frontend_routes()
    in_spec = spec_routes(spec)
    missing = sorted((fam, r) for fam, names in called.items() for r in names if (fam, r) not in in_spec)
    assert not missing, f"the frontend calls routes missing from openapi.yaml: {missing}"


def test_every_operation_records_its_legacy_address_and_review_state(spec):
    for path, item in spec["paths"].items():
        (method, op), = item.items()
        _api, family, name = path.strip("/").split("/")
        url = dict(staff="/scp/app-api.php", signin="/scp/signin-api.php", portal="/client-api.php")[family]
        assert op["x-legacy"] == f"{url}?r={name}", path
        assert isinstance(op["x-reviewed"], bool), path
        assert op["operationId"] == f"{family}_{name}", path


def test_reviewed_operations_describe_their_answer_and_their_input(spec):
    for path, item in spec["paths"].items():
        (method, op), = item.items()
        if not op["x-reviewed"]:
            continue
        ok = op["responses"]["200"]["content"]["application/json"]["schema"]
        assert ok.get("properties") or ok.get("$ref") or ok.get("allOf"), f"{path}: no response schema"
        if method == "post":
            assert "requestBody" in op, f"{path}: a POST without a request body"
