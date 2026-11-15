"""The DNS-01 (busy-ports) web mode helpers in scripts/vipbot, without Docker."""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_web_dns_helpers() -> None:
    result = subprocess.run(["bash", str(ROOT / "tests" / "web_dns.sh")],
                            cwd=ROOT, capture_output=True, text=True, timeout=60)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "0 failed" in result.stdout
