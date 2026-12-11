"""Shared-hosting ZIP package builder (`SpeediT-Host.zip`) for cPanel / DirectAdmin."""

from __future__ import annotations

import io
import json
import zipfile
from pathlib import Path
from typing import Any

from app.services import licserver

HOST_ZIP_NAME = "SpeediT-Host.zip"

_SETUP_NOTICE = """SpeediT - Shared Hosting (cPanel / DirectAdmin) Setup Guide
=============================================================

1. Create a folder OUTSIDE public_html (e.g. /home/<user>/SpeediT).
2. Open cPanel -> Setup Python App -> Create Application BEFORE extracting (so cPanel does not overwrite app/wsgi.py with "It works!"):
   - Python version: 3.11 or 3.12 (min 3.10)
   - Application root: SpeediT
   - Application URL: your HTTPS domain/subdomain (ensure valid SSL via AutoSSL)
   - Application startup file: app/wsgi.py  (Do NOT use passenger_wsgi.py!)
   - Application Entry point: application
3. Upload & Extract SpeediT-Host.zip inside /home/<user>/SpeediT (overwrite existing app/wsgi.py).
4. Back in Setup Python App: add requirements.txt -> Run Pip Install -> click RESTART.
5. Open https://<your-domain>/setup in your browser. No SSH terminal required!

Full guide: docs/CPANEL_HOST_INSTALL.md
"""


def _zip_write_bytes(zf: zipfile.ZipFile, arc: str, data: bytes, *, mode: int = 0o644) -> None:
    zi = zipfile.ZipInfo(arc)
    zi.compress_type = zipfile.ZIP_DEFLATED
    zi.external_attr = (0o100000 | mode) << 16
    zf.writestr(zi, data)


def build_host_zip(source: Path, *, bootstrap: dict[str, Any] | None = None) -> bytes:
    """Package the bot source tree cleanly into an upload-ready ZIP for shared hosting."""
    files = licserver.source_files(source)
    if not files:
        raise FileNotFoundError(f"no source files found in {source}")
    build = licserver.build_id(source)

    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", compression=zipfile.ZIP_DEFLATED, compresslevel=6) as zf:
        for rel in files:
            arc = rel.as_posix()
            if arc == "bootstrap.json" or arc.startswith("docker-compose") or arc.startswith("Dockerfile"):
                continue
            mode = 0o755 if (arc.startswith("scripts/") or arc.endswith(".sh")) else 0o644
            _zip_write_bytes(zf, arc, (source / rel).read_bytes(), mode=mode)
        _zip_write_bytes(zf, "BUILD", (build + "\n").encode("utf-8"))
        _zip_write_bytes(zf, "HOST_SETUP_NOTICE.txt", _SETUP_NOTICE.encode("utf-8"))
        if bootstrap:
            cleaned = {k: v for k, v in bootstrap.items() if v not in (None, "")}
            if cleaned:
                _zip_write_bytes(zf, "bootstrap.json", (json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n").encode("utf-8"))
    return buf.getvalue()
