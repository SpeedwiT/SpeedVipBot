"""Phase 4 tests: Direct HTTPS GitHub updater (private/public + package), environment-aware admin home,
and Host & Webhook management panel.
"""

from __future__ import annotations

import io
import json
import tarfile
from pathlib import Path
from typing import Any

import pytest
from aiogram.methods import DeleteWebhook, SetWebhook
from sqlalchemy import select

from app.config import Settings
from app.core.context import build_app
from app.core.runtime import close_runtime, resolve_runtime
from app.db.models import BotLicenseActivation, Setting
from app.handlers.admin.host_panel import HostPanelCB
from app.handlers.admin.updater import UpCB
from app.keyboards.common import AdminCB
from app.services import github_updater
from app.services.botlicense import now as bl_now
from app.services.settings import K
from app.texts import admin as t_admin
from app.texts import host_panel as t_hp
from app.texts import updater as t_up


class _FakeResponse:
    def __init__(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
        self.status = status
        self._body = body
        self.headers = headers or {}

    async def __aenter__(self) -> _FakeResponse:
        return self

    async def __aexit__(self, *args: Any) -> None:
        return None

    async def text(self) -> str:
        return self._body.decode("utf-8", errors="replace")

    async def read(self) -> bytes:
        return self._body


class _FakeHttpClient:
    def __init__(self) -> None:
        self.closed = False
        self.calls: list[tuple[str, str, dict[str, str], Any]] = []
        self.routes: dict[tuple[str, str], _FakeResponse] = {}

    def add_json(self, method: str, url: str, status: int, data: Any, headers: dict[str, str] | None = None) -> None:
        raw = json.dumps(data, ensure_ascii=False).encode("utf-8")
        self.routes[(method.upper(), url)] = _FakeResponse(status, raw, headers)

    def add_bytes(self, method: str, url: str, status: int, data: bytes, headers: dict[str, str] | None = None) -> None:
        self.routes[(method.upper(), url)] = _FakeResponse(status, data, headers)

    def get(self, url: str, headers: dict[str, str] | None = None, allow_redirects: bool = True) -> _FakeResponse:
        self.calls.append(("GET", url, dict(headers or {}), None))
        return self.routes.get(("GET", url), _FakeResponse(404, b'{"message":"Not Found"}'))

    def post(self, url: str, json: Any = None, headers: dict[str, str] | None = None) -> _FakeResponse:
        self.calls.append(("POST", url, dict(headers or {}), json))
        return self.routes.get(("POST", url), _FakeResponse(404, b'{"ok":false}'))

    async def close(self) -> None:
        self.closed = True


def _make_tar_gz(files: dict[str, bytes], *, symlinks: dict[str, str] | None = None) -> bytes:
    buf = io.BytesIO()
    with tarfile.open(fileobj=buf, mode="w:gz") as tf:
        for name, data in files.items():
            ti = tarfile.TarInfo(name=name)
            ti.size = len(data)
            tf.addfile(ti, io.BytesIO(data))
        for name, target in (symlinks or {}).items():
            ti = tarfile.TarInfo(name=name)
            ti.type = tarfile.SYMTYPE
            ti.linkname = target
            tf.addfile(ti)
    return buf.getvalue()


def test_parse_github_repo_variants():
    assert github_updater.parse_github_repo("SpeedwiT/SpeedVipBot") == "SpeedwiT/SpeedVipBot"
    assert github_updater.parse_github_repo("https://github.com/SpeedwiT/SpeedVipBot.git") == "SpeedwiT/SpeedVipBot"
    assert github_updater.parse_github_repo("https://github.com/SpeedwiT/SpeedVipBot/tree/main") == "SpeedwiT/SpeedVipBot"
    assert github_updater.parse_github_repo("git@github.com:SpeedwiT/SpeedVipBot.git") == "SpeedwiT/SpeedVipBot"
    with pytest.raises(ValueError):
        github_updater.parse_github_repo("not-a-repo")


async def test_github_private_and_public_check(app, tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    (source / "BUILD").write_text("111111111111\n")
    app.config = app.config.model_copy(update={"source_dir": str(source)})

    await app.settings.set(K.GITHUB_REPO, "SpeedwiT/SpeedVipBot")
    await app.settings.set(K.GITHUB_BRANCH, "main")
    await app.settings.set(K.GITHUB_TOKEN, "ghp_secret_test_token_1234")

    http = _FakeHttpClient()
    commits_url = "https://api.github.com/repos/SpeedwiT/SpeedVipBot/commits?sha=main&per_page=10"
    http.add_json(
        "GET",
        commits_url,
        200,
        [
            {"sha": "222222222222abcdef", "commit": {"message": "feat: add host updater\ndetails"}},
            {"sha": "111111111111000000", "commit": {"message": "prev commit"}},
        ],
    )

    res = await github_updater.check_host_updates(app, http_client=http)
    assert res.ok and res.source == "github" and res.private is True
    assert res.current == "111111111111" and res.latest == "222222222222"
    assert res.update_available is True
    assert res.changes == ["2222222 feat: add host updater"]
    assert http.calls[-1][2].get("Authorization") == "Bearer ghp_secret_test_token_1234"

    # Bad token (401)
    http.add_json("GET", commits_url, 401, {"message": "Bad credentials"})
    bad = await github_updater.check_host_updates(app, http_client=http)
    assert not bad.ok and "401/403" in bad.error

    # Public repo mode (empty token omits Authorization header)
    await app.settings.set(K.GITHUB_TOKEN, "")
    http.add_json("GET", commits_url, 200, [{"sha": "111111111111999999", "commit": {"message": "same"}}])
    same = await github_updater.check_host_updates(app, http_client=http)
    assert same.ok and same.private is False and same.update_available is False
    assert "Authorization" not in http.calls[-1][2]


async def test_install_host_update_github_preserves_runtime_and_touches_restart(app, tmp_path):
    source = tmp_path / "src"
    backup_dir = tmp_path / "backups"
    source.mkdir()
    backup_dir.mkdir()
    (source / ".env").write_text("BOT_TOKEN=keep-me\n")
    (source / "data").mkdir()
    (source / "data" / "speedit.db").write_bytes(b"sqlite-keep")
    (source / "backups").mkdir()
    (source / "backups" / "keep.tar.gz").write_bytes(b"backup-keep")
    (source / "BUILD").write_text("111111111111\n")

    app.config = app.config.model_copy(
        update={"source_dir": str(source), "backup_dir": str(backup_dir), "infra_mode": "host", "run_mode": "webhook"}
    )
    await app.settings.set(K.GITHUB_REPO, "SpeedwiT/SpeedVipBot")
    await app.settings.set(K.GITHUB_BRANCH, "main")
    await app.settings.set(K.GITHUB_TOKEN, "ghp_private_9999")

    tar_bytes = _make_tar_gz(
        {
            "SpeedwiT-SpeedVipBot-aaaa222/app/new_module.py": b"VERSION = 2\n",
            "SpeedwiT-SpeedVipBot-aaaa222/.env": b"OVERWRITE=BAD",
            "SpeedwiT-SpeedVipBot-aaaa222/data/speedit.db": b"CORRUPT",
            "SpeedwiT-SpeedVipBot-aaaa222/backups/keep.tar.gz": b"CORRUPT",
            "SpeedwiT-SpeedVipBot-aaaa222/README.md": b"# Updated\n",
        }
    )

    http = _FakeHttpClient()
    http.add_json(
        "GET",
        "https://api.github.com/repos/SpeedwiT/SpeedVipBot/commits?sha=main&per_page=10",
        200,
        [{"sha": "aaaa222233334444", "commit": {"message": "release v2"}}],
    )
    http.add_bytes(
        "GET",
        "https://api.github.com/repos/SpeedwiT/SpeedVipBot/tarball/main",
        200,
        tar_bytes,
    )

    outcome = await github_updater.install_host_update(app, http_client=http)
    assert outcome.ok
    assert outcome.previous_build == "111111111111"
    assert outcome.new_build == "aaaa22223333"
    assert outcome.updated_files == 2
    assert outcome.backup_name.endswith(".tar.gz")
    assert outcome.restarted_passenger is True

    assert (source / "app" / "new_module.py").read_bytes() == b"VERSION = 2\n"
    assert (source / "README.md").read_bytes() == b"# Updated\n"
    assert (source / ".env").read_text() == "BOT_TOKEN=keep-me\n"
    assert (source / "data" / "speedit.db").read_bytes() == b"sqlite-keep"
    assert (source / "backups" / "keep.tar.gz").read_bytes() == b"backup-keep"
    assert (source / "BUILD").read_text().strip() == "aaaa22223333"
    assert (source / ".install-mode").read_text().strip() == "git"
    assert (source / "tmp" / "restart.txt").is_file()

    # Check after update reports up-to-date
    recheck = await github_updater.check_host_updates(app, http_client=http)
    assert recheck.ok and recheck.update_available is False

    # Re-extracting an archive where README.md is unchanged and only new_module.py changed counts only 1 file
    tar_delta = _make_tar_gz(
        {
            "SpeedwiT-SpeedVipBot-bbbb333/app/new_module.py": b"VERSION = 3\n",
            "SpeedwiT-SpeedVipBot-bbbb333/README.md": b"# Updated\n",
        }
    )
    assert github_updater._safe_extract_tar_gz(tar_delta, source) == 1
    assert (source / "app" / "new_module.py").read_bytes() == b"VERSION = 3\n"


async def test_install_host_update_rejects_unsafe_tar_entries(app, tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    app.config = app.config.model_copy(update={"source_dir": str(source)})
    await app.settings.set(K.GITHUB_REPO, "SpeedwiT/SpeedVipBot")

    unsafe_tar = _make_tar_gz(
        {"SpeedwiT-SpeedVipBot-abc/app/ok.py": b"ok"},
        symlinks={"SpeedwiT-SpeedVipBot-abc/badlink": "/etc/passwd"},
    )
    http = _FakeHttpClient()
    http.add_json(
        "GET",
        "https://api.github.com/repos/SpeedwiT/SpeedVipBot/commits?sha=main&per_page=10",
        200,
        [{"sha": "cccc333344445555", "commit": {"message": "evil"}}],
    )
    http.add_bytes("GET", "https://api.github.com/repos/SpeedwiT/SpeedVipBot/tarball/main", 200, unsafe_tar)

    outcome = await github_updater.install_host_update(app, http_client=http, skip_backup=True)
    assert not outcome.ok
    assert "Unsafe link" in outcome.error
    assert not (source / "badlink").exists()


async def test_customer_package_host_check_and_install(app, session, tmp_path):
    source = tmp_path / "src"
    backup_dir = tmp_path / "backups"
    source.mkdir()
    backup_dir.mkdir()
    (source / "BUILD").write_text("oldbuild0001\n")
    (source / ".env").write_text("KEEP=1\n")

    session.add(
        BotLicenseActivation(
            nonce=987654321,
            code="SVL-TEST-CODE",
            days=30,
            activated_at=bl_now(),
            starts_at=bl_now(),
        )
    )
    await session.commit()

    app.config = app.config.model_copy(
        update={
            "source_dir": str(source),
            "backup_dir": str(backup_dir),
            "license_signing_key": None,
            "license_server": "https://lic.example.com",
            "license_code": "SVL-TEST-CODE",
            "infra_mode": "host",
        }
    )

    http = _FakeHttpClient()
    http.add_json(
        "POST",
        "https://lic.example.com/api/v1/version",
        200,
        {"ok": True, "build": "newbuild9999", "notes": "New UI\nBug fix"},
    )
    pkg_tar = _make_tar_gz({"app/pkg_file.py": b"PKG = True\n", ".env": b"BAD"})
    http.add_bytes(
        "POST",
        "https://lic.example.com/api/v1/package",
        200,
        pkg_tar,
        headers={"X-Build": "newbuild9999"},
    )

    chk = await github_updater.check_host_updates(app, http_client=http)
    assert chk.ok and chk.source == "package" and chk.update_available and chk.latest == "newbuild9999"

    res = await github_updater.install_host_update(app, http_client=http)
    assert res.ok and res.source == "package" and res.new_build == "newbuild9999"
    assert (source / "app" / "pkg_file.py").read_bytes() == b"PKG = True\n"
    assert (source / ".env").read_text() == "KEEP=1\n"
    assert (source / ".install-mode").read_text().strip() == "package"


async def test_sqlite_host_update_and_db_redis(tmp_path):
    sqlite_file = tmp_path / "data" / "speedit.db"
    backup_dir = tmp_path / "backups"
    source = tmp_path / "src"
    source.mkdir()
    backup_dir.mkdir()

    from cryptography.fernet import Fernet

    cfg = Settings(
        _env_file=None,
        bot_token="123456789:AAEexampleTokenForTestsOnly0123456789",
        admin_ids="1000",
        secret_key=Fernet.generate_key().decode(),
        infra_mode="host",
        run_mode="webhook",
        db_backend="sqlite",
        sqlite_path=str(sqlite_file),
        redis_mode="db",
        source_dir=str(source),
        backup_dir=str(backup_dir),
    )
    runtime = await resolve_runtime(cfg)
    app_sq = build_app(cfg, runtime.session_factory, runtime.redis)
    try:
        await app_sq.settings.set(K.GITHUB_REPO, "SpeedwiT/SpeedVipBot")
        tar_bytes = _make_tar_gz({"SpeedwiT-SpeedVipBot-fff/app/x.py": b"X = 1\n"})
        http = _FakeHttpClient()
        http.add_json(
            "GET",
            "https://api.github.com/repos/SpeedwiT/SpeedVipBot/commits?sha=main&per_page=10",
            200,
            [{"sha": "ffff000011112222", "commit": {"message": "sqlite test"}}],
        )
        http.add_bytes("GET", "https://api.github.com/repos/SpeedwiT/SpeedVipBot/tarball/main", 200, tar_bytes)

        out = await github_updater.install_host_update(app_sq, http_client=http)
        assert out.ok and out.new_build == "ffff00001111"
        cached = await github_updater.read_last_check(app_sq)
        assert cached is not None and cached.latest == "ffff00001111" and not cached.update_available
    finally:
        await app_sq.close()
        await close_runtime(runtime)


async def test_updater_telegram_ui_host_mode_and_private_repo_config(admin, app, session, tmp_path):
    source = tmp_path / "src"
    backup_dir = tmp_path / "backups"
    source.mkdir()
    backup_dir.mkdir()
    (source / "BUILD").write_text("000011112222\n")
    (source / ".env").write_text("KEEP=1\n")

    app.config = app.config.model_copy(
        update={"infra_mode": "host", "run_mode": "webhook", "source_dir": str(source), "backup_dir": str(backup_dir)}
    )

    http = _FakeHttpClient()
    commits_url = "https://api.github.com/repos/SpeedwiT/PrivateRepo/commits?sha=release&per_page=10"
    http.add_json(
        "GET",
        commits_url,
        200,
        [{"sha": "9999888877776666", "commit": {"message": "private release"}}],
    )
    http.add_bytes(
        "GET",
        "https://api.github.com/repos/SpeedwiT/PrivateRepo/tarball/release",
        200,
        _make_tar_gz({"SpeedwiT-PrivateRepo-9999/app/priv.py": b"PRIV=1\n"}),
    )
    app._http = http

    await admin.click_data(UpCB(action="home"))
    assert t_up.HOST_MODE_OK in admin.screen().text
    assert "نصب نشده" not in admin.screen().text

    # Configure private GitHub repo, branch, and PAT token in Telegram
    await admin.click(t_up.BTN_UP_GITHUB)
    await admin.click(t_up.BTN_GH_REPO)
    await admin.send("https://github.com/SpeedwiT/PrivateRepo.git")
    assert "SpeedwiT/PrivateRepo" in admin.screen().text

    await admin.click(t_up.BTN_GH_BRANCH)
    await admin.send("release")
    assert "release" in admin.screen().text

    await admin.click(t_up.BTN_GH_TOKEN)
    await admin.send("ghp_topsecret_pat_abcd")
    assert "رمزنگاری و ذخیره شد" in admin.screen().text

    # Verify PAT is encrypted at rest in database
    row = (await session.execute(select(Setting).where(Setting.key == K.GITHUB_TOKEN))).scalar_one()
    assert "ghp_topsecret_pat_abcd" not in str(row.value)
    assert await app.settings.get(K.GITHUB_TOKEN) == "ghp_topsecret_pat_abcd"

    # Back to updater screen -> check -> install -> confirm
    await admin.click("بازگشت ⏮")
    await admin.click(t_up.BTN_UP_CHECK)
    assert "آپدیت جدید موجود است" in admin.screen().text
    assert "private release" in admin.screen().text

    await admin.click(t_up.BTN_UP_INSTALL)
    await admin.click(t_up.BTN_UP_CONFIRM)
    assert "آپدیت مستقیم با موفقیت انجام شد" in admin.screen().text
    assert (source / "app" / "priv.py").read_bytes() == b"PRIV=1\n"
    assert (source / "tmp" / "restart.txt").is_file()


async def test_admin_home_environment_aware_and_host_panel_actions(admin, tg, app, mock_session, tmp_path):
    source = tmp_path / "src"
    source.mkdir()
    env_file = source / ".env"
    env_file.write_text('INFRA_MODE="host"\nWEBHOOK_BASE_URL="https://old.example.com"\n', encoding="utf-8")

    # 1. Default Linux/Polling admin_home shows BTN_RESTART
    await admin.send("/admin")
    labels_linux = {b.text for row in admin.screen().markup.inline_keyboard for b in row}
    assert t_admin.BTN_RESTART in labels_linux
    assert t_admin.BTN_HOST_PANEL not in labels_linux

    # 2. Switch to Host/Webhook mode -> admin_home swaps BTN_RESTART with BTN_HOST_PANEL
    app.config = app.config.model_copy(
        update={
            "infra_mode": "host",
            "run_mode": "webhook",
            "webhook_base_url": "https://old.example.com",
            "source_dir": str(source),
        }
    )
    await admin.send("/admin")
    labels_host = {b.text for row in admin.screen().markup.inline_keyboard for b in row}
    assert t_admin.BTN_HOST_PANEL in labels_host
    assert t_admin.BTN_RESTART not in labels_host

    # Non-super admin denied
    await tg.click_data(HostPanelCB(action="home"))
    assert tg.alerts()

    # Open host panel
    await admin.click_data(AdminCB(section="host_panel"))
    assert "مدیریت هاست و وب‌هوک" in admin.screen().text
    assert "https://old.example.com" in admin.screen().text

    # Sync webhook
    await admin.click(t_hp.BTN_SYNC_WH)
    set_reqs = [r for r in mock_session.requests if isinstance(r, SetWebhook)]
    assert len(set_reqs) == 1
    assert set_reqs[0].url.startswith("https://old.example.com/bot/webhook/")

    # Change webhook domain (reject invalid HTTP, accept HTTPS & update .env)
    await admin.click(t_hp.BTN_SET_DOMAIN)
    await admin.send("http://insecure.example.com")
    assert "https://" in admin.screen().text
    await admin.send("https://bot.newdomain.ir")
    assert "https://bot.newdomain.ir" in admin.screen().text
    assert app.config.webhook_base_url == "https://bot.newdomain.ir"
    assert 'WEBHOOK_BASE_URL="https://bot.newdomain.ir"' in env_file.read_text(encoding="utf-8")
    assert len([r for r in mock_session.requests if isinstance(r, SetWebhook)]) == 2

    # View Cron command
    await admin.click(t_hp.BTN_CRON_CMD)
    assert "/cron/tick?key=" in admin.screen().text
    await admin.click("بازگشت ⏮")

    # Run manual cron tick
    await admin.click(t_hp.BTN_RUN_CRON)
    panel_screen = admin.screen_with(t_hp.BTN_DEL_WH)
    assert "تسک‌های پس‌زمینه اجرا شدند" in panel_screen.text

    # Touch Passenger reload
    await admin.click(t_hp.BTN_RELOAD_PASSENGER)
    assert "tmp/restart.txt" in admin.screen_with(t_hp.BTN_DEL_WH).text
    assert (source / "tmp" / "restart.txt").is_file()

    # Delete webhook for Linux migration
    await admin.click(t_hp.BTN_DEL_WH)
    await admin.click(t_hp.BTN_DEL_WH_OK)
    del_reqs = [r for r in mock_session.requests if isinstance(r, DeleteWebhook)]
    assert len(del_reqs) == 1
    assert "وب‌هوک تلگرام پاک شد" in admin.screen_with(t_hp.BTN_DEL_WH).text


async def test_customer_hides_github_settings_and_cpanel_vendor_builds_host_package(admin, app, session, tmp_path):
    # Customer host install (no vendor signing key) must NOT expose GitHub settings UI
    cpanel_dir = tmp_path / "cpanel_src"
    (cpanel_dir / "app").mkdir(parents=True)
    (cpanel_dir / "app" / "wsgi.py").write_text("application = None\n", encoding="utf-8")
    (cpanel_dir / "app" / "main.py").write_text("X = 1\n", encoding="utf-8")

    # cPanel vendor without docker-compose.yml can still build host update tarballs (source .py preserved)
    from app.services import botlicense as bl, licserver
    from tests.conftest import ADMIN_ID, TEST_SIGNING_KEY

    pkg = licserver.build_package(cpanel_dir, protect=False)
    with tarfile.open(fileobj=io.BytesIO(pkg.data), mode="r:gz") as tf:
        assert "SpeedVipBot/app/main.py" in tf.getnames()

    app.config = app.config.model_copy(
        update={
            "infra_mode": "host",
            "run_mode": "webhook",
            "license_signing_key": None,
            "license_server": None,
            "source_dir": str(cpanel_dir),
        }
    )
    bot_id = int(app.config.bot_token.get_secret_value().split(":", 1)[0])
    code_str, _ = bl.sign_license(TEST_SIGNING_KEY, bot_id=bot_id, days=30, deadline_days=7)
    await bl.activate(app, session, code_str, user_id=ADMIN_ID)
    await session.commit()
    import time

    await app.settings.set(K.BOT_LICENSE_VERIFIED_AT, int(time.time()))
    app.config = app.config.model_copy(update={"license_server": "https://vendor.example.com/license"})
    assert (await bl.status(app, fresh=True)).active

    await admin.click_data(AdminCB(section="host_panel"))
    hp_labels = {b.text for row in admin.screen().markup.inline_keyboard for b in row}
    assert t_hp.BTN_GO_UPDATER_PKG in hp_labels
    assert t_hp.BTN_GO_UPDATER not in hp_labels

    await admin.click_data(UpCB(action="home"))
    up_labels = {b.text for row in admin.screen().markup.inline_keyboard for b in row}
    assert t_up.BTN_UP_GITHUB not in up_labels
    assert t_up.BTN_UP_SERVER in up_labels

    await admin.click_data(UpCB(action="gh"))
    assert admin.alerts() and t_up.GH_VENDOR_ONLY in admin.alerts()[-1]
