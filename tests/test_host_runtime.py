"""Phase 1 tests: SQLite backend, DbRedis/DbFSMStorage, auto-detect runtime, Webhook & Passenger WSGI."""

from __future__ import annotations

import asyncio
import io
import json
from datetime import datetime, timezone
from pathlib import Path

import pytest
from aiogram.fsm.storage.base import StorageKey
from aiogram.methods import SendMessage
from cryptography.fernet import Fernet

from app.bot_setup import create_bot, create_dispatcher
from app.config import Settings
from app.core.context import build_app
from app.core.db_redis import DbFSMStorage, DbRedis
from app.core.runtime import close_runtime, resolve_runtime
from app.db.compat import advisory_lock, upsert_insert
from app.db.models import Admin, Setting, User
from app.db.session import create_engine, create_session_factory, ensure_sqlite_schema
from app.services import botlicense as bl
from app.web_host import HostApplication
from tests.tg import TEXT_METHODS
from tests.conftest import TEST_PRIVATE
from tests.tg import MockSession, TgClient


def _detach_routers() -> None:
    from app.handlers import get_routers

    for router in get_routers():
        router._parent_router = None


def _sqlite_config(tmp_path: Path, **extra) -> Settings:
    params = dict(
        _env_file=None,
        bot_token="123456789:AAEexampleTokenForTestsOnly0123456789",
        admin_ids="1000",
        secret_key=Fernet.generate_key().decode(),
        sqlite_path=str(tmp_path / "speedit.db"),
        redis_host="",
    )
    params.update(extra)
    return Settings(**params)


async def test_sqlite_schema_upsert_utc_and_full_bot_dispatch(tmp_path):
    _detach_routers()
    cfg = _sqlite_config(tmp_path, db_backend="sqlite", redis_mode="db", license_signing_key=TEST_PRIVATE)
    engine = create_engine(cfg)
    kv_engine = create_engine(cfg, url=cfg.sqlite_kv_url)
    try:
        from app.db.session import ensure_kv_schema

        await ensure_sqlite_schema(engine)
        await ensure_kv_schema(kv_engine)
        sf = create_session_factory(engine)
        kv = DbRedis(create_session_factory(kv_engine))
        storage = DbFSMStorage(kv)
        app = build_app(cfg, sf, kv)
        session = MockSession()
        bot = create_bot(app, session=session)
        dp = create_dispatcher(app, storage)

        # Dispatch real /start update through full middleware stack on SQLite + DbRedis + DbFSMStorage
        tg = TgClient(dp, bot, session, user_id=6001, first_name="مریم", username="maryam")
        await tg.send("/start")
        assert tg.sent(TEXT_METHODS, chat_id=6001)

        # Verify SQLite persisted User with timezone-aware UTC datetimes and autoincrement/PK works
        async with sf() as s:
            u = await s.get(User, 6001)
            assert u is not None and u.full_name == "مریم"
            assert u.created_at.tzinfo == timezone.utc and u.last_seen_at.tzinfo == timezone.utc

            # Verify SettingsService upsert + Transfer Admin upsert + SQLite advisory lock
            await app.settings.set("support_username", "test_sup")
            assert await app.settings.get("support_username") == "test_sup"
            stmt = upsert_insert(s, Admin).values(user_id=6001, added_by=1000).on_conflict_do_nothing(
                index_elements=[Admin.user_id]
            )
            await s.execute(stmt)
            await advisory_lock(s, "domain", "example.ir")
            await s.commit()
            assert await s.get(Admin, 6001) is not None
    finally:
        _detach_routers()
        await kv_engine.dispose()
        await engine.dispose()


async def test_db_redis_commands_and_fsm_persistence(tmp_path):
    cfg = _sqlite_config(tmp_path, db_backend="sqlite", redis_mode="db")
    engine = create_engine(cfg)
    try:
        await ensure_sqlite_schema(engine)
        sf = create_session_factory(engine)
        r = DbRedis(sf)
        assert await r.ping() is True

        # set/get/nx/xx/ttl/incr/delete/exists/keys
        assert await r.set("k1", "سلام", ex=60) is True
        assert await r.get("k1") == "سلام".encode("utf-8")
        assert await r.set("k1", "دوم", nx=True) is None
        assert await r.set("missing", "v", xx=True) is None
        assert await r.exists("k1", "nope") == 1
        assert await r.ttl("k1") > 0
        assert await r.ttl("nope") == -2

        assert await r.incr("cnt") == 1
        assert await r.incr("cnt", 4) == 5
        assert await r.keys("k*") == [b"k1"]

        # list operations
        assert await r.rpush("lst", "a", "b") == 2
        assert await r.lpush("lst", "z") == 3
        assert await r.lrange("lst", 0, -1) == [b"z", b"a", b"b"]
        await r.ltrim("lst", -2, -1)
        assert await r.lrange("lst", 0, -1) == [b"a", b"b"]
        assert await r.delete("k1", "cnt", "lst") == 3

        # FSM persistence across fresh DbFSMStorage instance (simulating Passenger restart)
        fsm1 = DbFSMStorage(r)
        key = StorageKey(bot_id=123, chat_id=5001, user_id=5001)
        await fsm1.set_state(key, "step:confirm")
        await fsm1.set_data(key, {"amount": 50000, "note": "تست"})

        fsm2 = DbFSMStorage(DbRedis(sf))
        assert await fsm2.get_state(key) == "step:confirm"
        assert await fsm2.get_data(key) == {"amount": 50000, "note": "تست"}
    finally:
        await engine.dispose()


async def test_auto_detect_runtime_falls_back_to_sqlite_and_db_redis(tmp_path):
    # Unreachable PG & Redis ports + infra_mode=auto -> seamlessly resolves SQLite + DbRedis
    cfg = _sqlite_config(
        tmp_path,
        infra_mode="auto",
        db_backend="auto",
        redis_mode="auto",
        postgres_host="127.0.0.1",
        postgres_port=1,
        postgres_password="bad",
        redis_host="127.0.0.1",
        redis_port=1,
    )
    info = await resolve_runtime(cfg, for_http_host=True)
    try:
        assert info.db_backend == "sqlite"
        assert info.redis_backend == "db"
        assert info.run_mode == "webhook"
        assert info.queue is None
        assert (tmp_path / "speedit.db").is_file()
    finally:
        await close_runtime(info)

    # Strict server mode must NOT silently fall back
    strict_cfg = _sqlite_config(
        tmp_path,
        infra_mode="server",
        db_backend="postgres",
        redis_mode="redis",
        postgres_host="127.0.0.1",
        postgres_port=1,
        postgres_password="bad",
        redis_host="127.0.0.1",
        redis_port=1,
    )
    with pytest.raises(Exception):
        await resolve_runtime(strict_cfg)


async def test_webhook_and_mounted_license_endpoints_over_host_application(tmp_path):
    _detach_routers()
    cfg = _sqlite_config(
        tmp_path,
        db_backend="sqlite",
        redis_mode="db",
        license_signing_key=TEST_PRIVATE,
        webhook_base_url="https://bot.example.com",
    )
    info = await resolve_runtime(cfg, for_http_host=True)
    session = MockSession()
    app = build_app(cfg, info.session_factory, info.redis, info.queue)
    bot = create_bot(app, session=session)
    dp = create_dispatcher(app, info.storage)
    host = HostApplication(config=cfg, runtime=info, app=app, bot=bot, dp=dp, vendor_bot="SpeediTBot")
    try:
        st, _, raw = await host.handle_http(method="GET", path="/health")
        assert st == 200 and json.loads(raw)["db"] == "sqlite"

        update_payload = json.dumps(
            {
                "update_id": 1,
                "message": {
                    "message_id": 10,
                    "date": int(datetime.now(timezone.utc).timestamp()),
                    "chat": {"id": 7001, "type": "private"},
                    "from": {"id": 7001, "is_bot": False, "first_name": "Hossein"},
                    "text": "/start",
                    "entities": [{"type": "bot_command", "offset": 0, "length": 6}],
                },
            }
        ).encode("utf-8")

        # Missing/wrong secret -> 403
        st_bad, _, _ = await host.handle_http(
            method="POST",
            path="/bot/webhook/wrong",
            headers={"X-Telegram-Bot-Api-Secret-Token": "wrong"},
            body=update_payload,
        )
        assert st_bad == 403

        # Valid secret -> processes /start and sends welcome message
        st_ok, _, _ = await host.handle_http(
            method="POST",
            path=f"/bot/webhook/{cfg.resolved_webhook_secret}",
            headers={"X-Telegram-Bot-Api-Secret-Token": cfg.resolved_webhook_secret},
            body=update_payload,
        )
        assert st_ok == 200
        assert any(isinstance(m, TEXT_METHODS) and m.chat_id == 7001 for m in session.requests)

        # Vendor license server mounted under /license/...
        st_lic, _, raw_lic = await host.handle_http(method="GET", path="/license/health")
        assert st_lic == 200 and json.loads(raw_lic)["ok"] is True

        st_inst, _, raw_inst = await host.handle_http(
            method="GET", path="/license/install", headers={"Host": "bot.example.com"}, scheme="https"
        )
        assert st_inst == 200 and b"https://bot.example.com/license" in raw_inst
    finally:
        await host.close()


def test_passenger_wsgi_bridge_unconfigured_and_health(tmp_path, monkeypatch):
    import app.wsgi as wsgi_mod
    import passenger_wsgi

    bridge = wsgi_mod._RuntimeBridge()
    monkeypatch.setattr(wsgi_mod, "ROOT", tmp_path)
    monkeypatch.delenv("BOT_TOKEN", raising=False)

    statuses: list[str] = []

    def _start_resp(status, headers):
        statuses.append(status)

    orig_bridge = wsgi_mod._BRIDGE
    monkeypatch.setattr(wsgi_mod, "_BRIDGE", bridge)
    try:
        out = passenger_wsgi.application({"REQUEST_METHOD": "GET", "PATH_INFO": "/setup"}, _start_resp)
        assert statuses[-1].startswith("200")
        assert "نصب هوشمند" in out[0].decode("utf-8")

        out_other = wsgi_mod.application({"REQUEST_METHOD": "GET", "PATH_INFO": "/other"}, _start_resp)
        assert statuses[-1].startswith("503")
        assert json.loads(out_other[0])["setup_required"] is True
    finally:
        bridge.shutdown()
        monkeypatch.setattr(wsgi_mod, "_BRIDGE", orig_bridge)
