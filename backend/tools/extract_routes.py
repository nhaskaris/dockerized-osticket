"""Reads the PHP API files and lists every route with what its code shows: HTTP method, query parameters, body
fields, permission checks, error statuses and the top-level keys of the JSON it returns.

It is a reading aid, not a PHP parser. build_openapi.py uses it once to bootstrap openapi.yaml; after that the
contract is edited by hand and test_contract.py only checks that no route in the code or in the frontend is
missing from it."""

import json
import re
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parents[2]
UPLOAD = REPO / "osTicket" / "upload"
FRONTEND = REPO / "frontend" / "src"

# family -> (public URL of the endpoint, files that hold its routes)
FAMILIES = {
    "staff": (
        "/scp/app-api.php",
        [
            "scp/app-api.php", "scp/app-manage.php", "scp/app-queue.php", "scp/app-settings.php",
            "scp/app-admin.php", "scp/app-assets.php", "scp/app-audit.php", "scp/app-system.php",
            "scp/app-upgrade.php",
        ],
    ),
    "signin": ("/scp/signin-api.php", ["scp/signin-api.php"]),
    "portal": (
        "/client-api.php",
        [
            "client-api.php", "include/client/api/account.php", "include/client/api/kb.php",
            "include/client/api/status.php", "include/client/api/tickets.php",
        ],
    ),
}

NAME = r"([a-z][a-z0-9_]*)"
SINGLE = re.compile(r"\$route\s*===?\s*'" + NAME + r"'")
IN_ARRAY = re.compile(r"in_array\(\s*\$route\s*,\s*array\(([^)]*)\)")
CASE_ROUTE = re.compile(r"case\s+'(manage[a-z0-9_]+)'\s*:")


def route_names(text: str) -> set[str]:
    names = set(SINGLE.findall(text))
    for group in IN_ARRAY.findall(text):
        names |= set(re.findall(r"'" + NAME + r"'", group))
    names |= set(CASE_ROUTE.findall(text))
    return names


def top_level_keys(array_text: str) -> list[str]:
    """Keys at depth 0 of the text inside `array(` ... `)`."""
    keys, depth, i = [], 0, 0
    while i < len(array_text):
        c = array_text[i]
        if c in "([":
            depth += 1
        elif c in ")]":
            depth -= 1
        elif c == "'" and depth == 0:
            j = array_text.find("'", i + 1)
            if j > 0 and array_text[j + 1 : j + 5].lstrip().startswith("=>"):
                keys.append(array_text[i + 1 : j])
            i = j
        elif c == "'":
            i = array_text.find("'", i + 1)
        i += 1
    return keys


def app_json_calls(body: str):
    """Yield (array text, status) for each app_json/cl_json/...(array(...)[, status]) call."""
    for m in re.finditer(r"(?:app|cl|si|ad)_json\(\s*array\(", body):
        i, depth = m.end(), 1
        while i < len(body) and depth:
            c = body[i]
            if c == "'":
                i = body.find("'", i + 1)
            elif c == "(":
                depth += 1
            elif c == ")":
                depth -= 1
            i += 1
        inner = body[m.end() : i - 1]
        tail = re.match(r"\s*,\s*(\d{3})\s*\)", body[i:])
        yield inner, int(tail.group(1)) if tail else 200


def block_for(text: str, name: str):
    """The body of the first `if ($route === 'name' ...) {` block, or None."""
    m = re.search(r"^[ \t]*if \([^\n]*\$route\s*===?\s*'" + name + r"'[^\n]*\)\s*\{", text, re.M)
    if not m:
        return None
    indent = re.match(r"[ \t]*", m.group(0)).group(0)
    end = re.compile(r"^" + indent + r"\}", re.M).search(text, m.end())
    return text[m.end() : end.start() if end else len(text)]


def analyse(body: str | None):
    if body is None:
        return {"analysed": False}
    ok_keys, errors = [], []
    for inner, status in app_json_calls(body):
        if status >= 400 or inner.lstrip().startswith("'error'"):
            errors.append(status if status >= 400 else 400)
        else:
            ok_keys.append(top_level_keys(inner))
    longest = max(ok_keys, key=len) if ok_keys else []
    return {
        "analysed": True,
        "post": bool(re.search(r"REQUEST_METHOD'\]\s*!==\s*'POST'|_post\(\)|app_body\(\)|\$_POST|cl_body\(", body)),
        "query": sorted(set(re.findall(r"\$_(?:GET|REQUEST)\['([A-Za-z0-9_]+)'\]", body))),
        "body": sorted(set(re.findall(r"\$(?:in|body|data)\['([A-Za-z0-9_]+)'\]", body))),
        "perms": sorted(
            set(re.findall(r"hasPerm\(([^)]*)\)", body))
            | set(re.findall(r"\b((?:app|ad|st|qe)_[a-z_]*(?:need|admin)[a-z_]*)\(", body))
        ),
        "admin": "isAdmin()" in body,
        "errors": sorted(set(errors)),
        "response": longest,
        "upload": "app_uploads(" in body or "$_FILES" in body,
    }


def frontend_routes() -> dict[str, set[str]]:
    """Route names the React code calls, by file family, found by the way it calls the endpoints."""
    found: dict[str, set[str]] = {"staff": set(), "signin": set(), "portal": set()}
    for path in sorted(FRONTEND.glob("*.ts*")):
        text = path.read_text(encoding="utf-8")
        fam = "portal" if path.name in ("capi.ts",) or path.name.startswith(("Portal", "client-")) else "staff"
        if path.name == "SignIn.tsx":
            fam = "signin"
        for r in re.findall(r"\br:\s*'" + NAME + r"'", text):
            found[fam].add(r)
        for r in re.findall(r"(?<![.\w])(?:send|sendForm|post|get)(?:<[^>(]*>)?\(\s*'" + NAME + r"'", text):
            found[fam].add(r)
    return found


def main():
    result = {}
    for fam, (url, files) in FAMILIES.items():
        texts = {f: (UPLOAD / f).read_text(encoding="utf-8") for f in files}
        for f, text in texts.items():
            for name in sorted(route_names(text)):
                entry = analyse(block_for(text, name))
                entry.update({"family": fam, "file": f, "url": url})
                result[f"{fam}:{name}"] = entry
    json.dump({"routes": result, "frontend": {k: sorted(v) for k, v in frontend_routes().items()}}, sys.stdout, indent=1)


if __name__ == "__main__":
    main()
