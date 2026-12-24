"""Signature Version 4 with the standard library only, so the plugin needs nothing bundled."""

import hashlib
import hmac
import json
import urllib.parse
import urllib.request
from datetime import UTC, datetime

from osticket_plugin import storage


def _hmac(key, text):
    return hmac.new(key, text.encode(), hashlib.sha256).digest()


def signature(method, path, headers, payload_hash, secret, region, when):
    """headers: lower-case names, all signed. Returns (signed header names, scope, signature)."""
    names = ";".join(sorted(headers))
    canonical = "\n".join([method, path, "", "".join(f"{n}:{headers[n].strip()}\n" for n in sorted(headers)), names,
                           payload_hash])
    scope = f"{when[:8]}/{region}/s3/aws4_request"
    to_sign = "\n".join(["AWS4-HMAC-SHA256", when, scope, hashlib.sha256(canonical.encode()).hexdigest()])
    key = ("AWS4" + secret).encode()
    for part in scope.split("/"):
        key = _hmac(key, part)
    return names, scope, hmac.new(key, to_sign.encode(), hashlib.sha256).hexdigest()


def send(method, key, attrs, settings, data=b""):
    try:
        stored = json.loads(attrs or "{}")
    except ValueError:
        stored = {}
    bucket = stored.get("bucket") or settings.get("bucket", "")
    folder = stored.get("folder", settings.get("folder", "")).strip("/")
    region = settings.get("region") or "us-east-1"
    endpoint = (settings.get("endpoint") or f"https://s3.{region}.amazonaws.com").rstrip("/")
    if not endpoint.startswith(("https://", "http://")):
        raise ValueError("The service address must start with https://")
    path = urllib.parse.quote("/" + "/".join(filter(None, [bucket, folder, key])), safe="/-_.~")
    when = datetime.now(UTC).strftime("%Y%m%dT%H%M%SZ")
    digest = hashlib.sha256(data).hexdigest()
    headers = {"host": urllib.parse.urlsplit(endpoint).netloc, "x-amz-content-sha256": digest, "x-amz-date": when}
    names, scope, signed = signature(method, path, headers, digest, settings.get("secret_key", ""), region, when)
    headers["Authorization"] = (f"AWS4-HMAC-SHA256 Credential={settings.get('access_key', '')}/{scope}, "
                                f"SignedHeaders={names}, Signature={signed}")
    request = urllib.request.Request(endpoint + path, data=data if method == "PUT" else None, headers=headers, method=method)
    with urllib.request.urlopen(request, timeout=30) as response:  # nosec B310
        return response.read()


@storage("3", "S3")
class S3:
    def read(self, key, attrs, settings):
        return send("GET", key, attrs, settings)

    def write(self, key, data, settings):
        attrs = json.dumps({"bucket": settings.get("bucket", ""), "folder": settings.get("folder", "")})
        send("PUT", key, attrs, settings, data)
        return attrs

    def delete(self, key, attrs, settings):
        send("DELETE", key, attrs, settings)
