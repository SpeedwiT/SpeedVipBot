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

1. Extract this archive into your Python app folder (e.g. /home/<user>/speedit).
2. Open cPanel -> Setup Python App (Python 3.11 or 3.12):
   - Application root: your extracted folder
   - Application URL: your HTTPS domain/subdomain
   - Application startup file: passenger_wsgi.py
   - Application Entry point: application
3. Click "Run Pip Install" on requirements.txt (or run pip install -r requirements.txt once).
4. Open https://<your-domain>/setup in your browser and follow the interactive setup wizard.
   No SSH terminal is required!

Full guide: docs/HOST_INSTALL.md
"""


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
            if arc == "bootstrap.json":
                continue
            zf.writestr(arc, (source / rel).read_bytes())
        zf.writestr("BUILD", build + "\n")
        zf.writestr("HOST_SETUP_NOTICE.txt", _SETUP_NOTICE)
        if bootstrap:
            cleaned = {k: v for k, v in bootstrap.items() if v not in (None, "")}
            if cleaned:
                zf.writestr("bootstrap.json", json.dumps(cleaned, ensure_ascii=False, indent=2) + "\n")
    return buf.getvalue()
