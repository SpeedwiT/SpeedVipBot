"""The shared-proxy Caddyfile generation in scripts/vipbot: one route per tenant, no Docker."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_managed_proxy_render() -> None:
    result = subprocess.run(
        ["bash", str(ROOT / "tests" / "managed_caddy.sh")],
        cwd=ROOT, capture_output=True, text=True, timeout=60,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 failed" in result.stdout
