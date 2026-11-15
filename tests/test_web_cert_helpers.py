"""The certificate helpers inside `scripts/vipbot`, run against real local TLS servers.

These are the part that decides whether the admin is told "https works" or "the certificate was
not issued", so they are exercised for real — a live handshake with openssl — rather than mocked:
the bug they exist to prevent is precisely a server that looks fine and serves no valid
certificate.
"""

from __future__ import annotations

import shutil
import subprocess
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "tests" / "cert_helpers.sh"


@pytest.mark.skipif(shutil.which("openssl") is None, reason="needs openssl")
def test_certificate_helpers() -> None:
    result = subprocess.run(
        ["bash", str(SCRIPT)], cwd=ROOT, capture_output=True, text=True, timeout=180
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 failed" in result.stdout
