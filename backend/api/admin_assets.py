"""The Asset Manager (app-assets.php): images kept in the site's /images/ folder, used by their address in e-mail
templates, pages and signatures. The folder is served by the web server, so only raster images get in."""

import os
import re
import secrets
from pathlib import Path
from urllib.parse import quote

from django.conf import settings
from django.utils import timezone

from .mail import system
from .problems import Problem

MAX_SIZE = 5 * 1024 * 1024
MAGIC = {"jpg": (b"\xff\xd8\xff",), "jpeg": (b"\xff\xd8\xff",), "png": (b"\x89PNG\r\n\x1a\n",),
         "gif": (b"GIF87a", b"GIF89a"), "webp": (b"RIFF",)}  # SVG is left out on purpose: it can carry script


def _folder() -> Path:
    folder = Path(settings.OST_ASSETS_DIR) if settings.OST_ASSETS_DIR else None
    if folder is None or not folder.is_dir():
        raise Problem(503, "unavailable", "The images folder is not available to this server")
    return folder


def _extension(name: str) -> str:
    return name.rpartition(".")[2].lower() if "." in name else ""


def _row(path: Path, base: str) -> dict:
    return {"name": path.name, "image": _extension(path.name) in MAGIC, "url": f"{base}/images/{quote(path.name)}",
            "size": path.stat().st_size}


def listed() -> list[dict]:
    base = system.base_url()
    return [_row(p, base) for p in sorted(_folder().iterdir())
            if not p.name.startswith(".") and p.is_file() and not p.is_symlink()]


def _safe_name(upload) -> str:
    name = os.path.basename(upload.name or "")
    if name in ("", "blob"):
        name = f"pasted_{timezone.now():%Y%m%d_%H%M%S}.png"
    extension = _extension(name)
    if extension not in MAGIC:
        raise Problem(422, "invalid", "Only JPG, PNG, GIF and WebP images are allowed.")
    head = upload.read(12)
    upload.seek(0)
    if not head.startswith(MAGIC[extension]) or (extension == "webp" and head[8:12] != b"WEBP"):
        raise Problem(422, "invalid", "Only JPG, PNG, GIF and WebP images are allowed.")
    stem = re.sub(r"[^a-zA-Z0-9_-]", "_", name.rpartition(".")[0]).strip("_")[:100] or "image"
    return f"{stem}.{extension}"  # one dot only: "a.php.png" becomes "a_php.png"


def save(upload) -> str:
    folder = _folder()
    if upload.size > MAX_SIZE:
        raise Problem(422, "invalid", "File is too large (maximum 5 MB).")
    name = _safe_name(upload)
    partial = folder / f".upload-{secrets.token_hex(8)}"
    try:
        with partial.open("xb") as out:
            for chunk in upload.chunks():
                out.write(chunk)
        partial.chmod(0o644)
        os.replace(partial, folder / name)
    except OSError:
        raise Problem(503, "unavailable", "The file could not be stored") from None
    finally:
        partial.unlink(missing_ok=True)
    return name


def delete(name: str) -> None:
    path = _folder() / name
    if (os.path.basename(name) != name or name.startswith(".") or _extension(name) not in MAGIC
            or path.is_symlink() or not path.is_file()):
        raise Problem(404, "not-found", "No such image")
    try:
        path.unlink()
    except OSError:
        raise Problem(503, "unavailable", "The file could not be deleted") from None
