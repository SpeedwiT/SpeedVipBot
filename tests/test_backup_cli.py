"""CLI tool `python -m app.tools.backup` (contract used by the bash `vipbot` CLI)."""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import pytest
from aiogram.methods import SendDocument

from app.db.models import User
from app.services import backup as svc
from app.services.settings import K
from app.tools import backup as tool
from tests.factories import make_user

ROOT = Path(__file__).resolve().parents[1]


@pytest.fixture
def cli_config(config, tmp_path):
    return config.model_copy(update={"backup_dir": str(tmp_path / "backups")})


async def run(cli_config, capsys, *argv: str) -> tuple[int, str, str]:
    code = await tool.run(list(argv), cli_config)
    out = capsys.readouterr()
    return code, out.out, out.err


async def test_create_list_inspect_prune(cli_config, capsys, session):
    await make_user(session, 4001, full_name="کاربر")
    code, out, _ = await run(cli_config, capsys, "create")
    assert code == 0
    last = out.strip().splitlines()[-1].split(" ")
    assert last[0] == "OK" and Path(last[1]).is_absolute() and Path(last[1]).exists()
    assert int(last[2]) == Path(last[1]).stat().st_size
    name = Path(last[1]).name

    code, out, _ = await run(cli_config, capsys, "list")
    assert code == 0
    fields = out.strip().split("\t")
    assert fields[0] == name and int(fields[1]) > 0 and fields[2].endswith("+00:00")

    code, out, _ = await run(cli_config, capsys, "inspect", name)  # relative to BACKUP_DIR
    assert code == 0 and "Valid SpeedVipBot backup" in out and "users" in out and "Source:          cli" in out

    for i in range(3):
        (Path(cli_config.backup_dir) / f"speedvipbot-backup-2025010{i + 1}-000000.tar.gz").write_bytes(b"x")
    code, out, _ = await run(cli_config, capsys, "prune", "--keep", "2")
    assert code == 0 and out.count("Deleted speedvipbot-backup-") == 2
    assert len(svc.list_backups(cli_config.backup_dir)) == 2
    code, _, err = await run(cli_config, capsys, "prune", "--keep", "0")
    assert code == 1 and "Error" in err


async def test_inspect_invalid_exit_2(cli_config, capsys, tmp_path):
    bad = tmp_path / "bad.tar.gz"
    bad.write_bytes(b"garbage")
    code, _, err = await run(cli_config, capsys, "inspect", str(bad))
    assert code == 2 and "corrupt" in err
    code, _, err = await run(cli_config, capsys, "inspect", "missing.tar.gz")
    assert code == 2 and "not found" in err
    code, _, err = await run(cli_config, capsys, "restore", str(bad), "--yes")
    assert code == 2


async def test_restore_requires_yes_and_restores(cli_config, capsys, session_factory):
    async with session_factory() as s:
        await make_user(s, 4001)
    code, out, _ = await run(cli_config, capsys, "create")
    path = out.strip().splitlines()[-1].split(" ")[1]
    async with session_factory() as s:
        await make_user(s, 4002)
    code, _, err = await run(cli_config, capsys, "restore", path)
    assert code == 1 and "--yes" in err
    code, out, _ = await run(cli_config, capsys, "restore", path, "--yes")
    assert code == 0, out
    assert "users" in out and out.strip().endswith("OK")
    async with session_factory() as s:
        assert await s.get(User, 4001) is not None and await s.get(User, 4002) is None


async def test_auto_settings(cli_config, capsys, app):
    code, out, _ = await run(cli_config, capsys, "auto")
    assert code == 0 and "enabled: yes" in out and "interval_hours: 24" in out and "destination: admins" in out
    code, out, _ = await run(cli_config, capsys, "auto", "--interval", "6", "--disable", "--keep", "5", "--send", "off")
    assert code == 0 and "interval_hours: 6" in out and "enabled: no" in out
    app.settings.clear_cache()
    assert await app.settings.get(K.BACKUP_INTERVAL_HOURS) == 6
    assert await app.settings.get(K.BACKUP_AUTO_ENABLED) is False
    assert await app.settings.get(K.BACKUP_KEEP) == 5
    assert await app.settings.get(K.BACKUP_SEND) is False
    code, _, err = await run(cli_config, capsys, "auto", "--interval", "500")
    assert code == 1 and "between 1 and 168" in err
    code, _, _ = await run(cli_config, capsys, "bogus")
    assert code == 1


async def test_create_send_uses_short_lived_bot(cli_config, capsys, monkeypatch, mock_session):
    import app.bot_setup as bot_setup

    real = bot_setup.create_bot
    monkeypatch.setattr(bot_setup, "create_bot", lambda application, session=None: real(application, session=mock_session))
    code, out, _ = await run(cli_config, capsys, "create", "--send")
    assert code == 0 and "Sent to 1 chat(s)" in out
    assert [int(r.chat_id) for r in mock_session.requests if isinstance(r, SendDocument)] == [1000]


def test_subprocess_contract(tmp_path):
    env = dict(os.environ, BACKUP_DIR=str(tmp_path))
    result = subprocess.run([sys.executable, "-m", "app.tools.backup", "create"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=120)
    assert result.returncode == 0, result.stderr
    ok, path, size = result.stdout.strip().splitlines()[-1].split(" ")
    assert ok == "OK" and Path(path).parent == tmp_path and int(size) > 0
    listed = subprocess.run([sys.executable, "-m", "app.tools.backup", "list"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert listed.returncode == 0 and listed.stdout.split("\t")[0] == Path(path).name
    (tmp_path / "junk.tar.gz").write_bytes(b"junk")
    bad = subprocess.run([sys.executable, "-m", "app.tools.backup", "inspect", "junk.tar.gz"], cwd=ROOT, env=env, capture_output=True, text=True, timeout=60)
    assert bad.returncode == 2
