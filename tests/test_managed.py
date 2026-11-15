"""Managed hosting control plane: token handling, job protocol and lifecycle (no Docker needed)."""

from __future__ import annotations

import json

import pytest

from app.db.models import managed as M
from app.services import managed
from app.services.settings import K

TOKEN = "7654321098:AAE_exampleTokenForManagedHostingTests0123456"


@pytest.fixture
def control(app, tmp_path, monkeypatch):
    monkeypatch.setattr(managed, "base_dir", lambda _app: tmp_path / "managed")
    return tmp_path / "managed"


def test_token_helpers():
    assert managed.parse_bot_id(TOKEN) == 7654321098
    assert managed.looks_like_token(TOKEN)
    assert not managed.looks_like_token("not a token")
    assert managed.parse_bot_id("nope") is None


async def test_validate_token_rejects_bad_token(app):
    with pytest.raises(managed.ManagedError):
        await managed.validate_token(app, "garbage")


async def test_create_and_provision_writes_job(app, session, control):
    m = await managed.create(
        app, session, token=TOKEN, admin_telegram_id=555, bot_id=7654321098,
        bot_username="customer_bot", site_enabled=True,
    )
    assert m.slug.startswith("mb") and m.db_name == f"vipbot_{m.slug}"
    assert m.status == M.STATUS_PENDING
    # token is stored encrypted and recoverable
    assert m.token_enc != TOKEN and managed.decrypt_token(app, m) == TOKEN

    job_id = await managed.provision(app, m, by=1000)
    assert m.status == M.STATUS_PROVISIONING
    job = json.loads((control / "jobs" / f"{job_id}.json").read_text(encoding="utf-8"))
    assert job["action"] == "provision" and job["slug"] == m.slug
    assert job["token"] == TOKEN and job["admin_id"] == 555
    assert job["db_name"] == m.db_name and job["site_enabled"] is True


async def test_lifecycle_actions_set_desired_and_queue(app, session, control):
    m = await managed.create(app, session, token=TOKEN, admin_telegram_id=1, bot_id=7654321098, bot_username="b")
    await managed.stop(app, m)
    assert m.desired == M.DESIRED_STOPPED and m.suspended is True
    await managed.start(app, m)
    assert m.desired == M.DESIRED_RUNNING and m.suspended is False
    await managed.restart(app, m)
    assert m.restarts == 1
    rid = await managed.remove(app, m)
    assert m.status == M.STATUS_REMOVING and m.desired == M.DESIRED_REMOVED
    # four distinct job files queued
    jobs = list((control / "jobs").glob("*.json"))
    assert len(jobs) >= 4
    assert json.loads((control / "jobs" / f"{rid}.json").read_text())["action"] == "remove"


async def test_read_and_apply_status(app, session, control):
    m = await managed.create(app, session, token=TOKEN, admin_telegram_id=1, bot_id=7654321098, bot_username="b")
    (control / "status").mkdir(parents=True, exist_ok=True)
    (control / "status" / f"{m.slug}.json").write_text(
        json.dumps({"state": "running", "cpu": "2%", "mem": "90MB", "uptime": "3h", "at": 123})
    )
    st = managed.read_status(app, m.slug)
    assert st is not None and st.running and st.cpu == "2%"
    managed.apply_status(m, st)
    assert m.status == M.STATUS_RUNNING and m.last_seen_at is not None


async def test_capacity(app, session, control):
    assert await managed.at_capacity(app, session) is False  # 0 = unlimited
    await app.settings.set(K.MANAGED_CAPACITY, 1)
    await managed.create(app, session, token=TOKEN, admin_telegram_id=1, bot_id=7654321098, bot_username="b")
    await session.flush()
    assert await managed.at_capacity(app, session) is True


# ---- per-tenant website: domain jobs, site-status folding, result parsing ------------------


def test_normalize_site_domain():
    assert managed.normalize_site_domain("https://Shop.Example.IR/path") == "shop.example.ir"
    assert managed.normalize_site_domain("  shop.example.ir  ") == "shop.example.ir"
    assert managed.normalize_site_domain("shop.example.ir:8080") == "shop.example.ir"
    assert managed.normalize_site_domain("localhost") is None
    assert managed.normalize_site_domain("not a domain") is None
    assert managed.normalize_site_domain("") is None


def test_parse_site_line():
    ok = managed.parse_site_line("site=ok domain=shop.ir issuer=Let's Encrypt R11 until=Feb 1 2027")
    assert ok.state == "ok" and ok.domain == "shop.ir" and ok.issuer == "Let's Encrypt R11"
    assert "2027" in ok.until and ok.working

    bad = managed.parse_site_line("site=none domain=shop.ir reason=no solvers available")
    assert bad.state == "none" and bad.reason == "no solvers available" and not bad.working

    assert managed.parse_site_line("nothing here").state == ""


async def test_set_site_queues_a_domain_job(app, session, control):
    m = await managed.create(app, session, token=TOKEN, admin_telegram_id=1, bot_id=7654321098,
                             bot_username="b", site_enabled=True)
    job_id = await managed.set_site(app, m, "shop.example.ir", by=1000)
    assert m.site_domain == "shop.example.ir" and m.site_state == "pending"
    job = json.loads((control / "jobs" / f"{job_id}.json").read_text(encoding="utf-8"))
    assert job["action"] == "site_set" and job["domain"] == "shop.example.ir"


async def test_disable_site_queues_an_off_job(app, session, control):
    m = await managed.create(app, session, token=TOKEN, admin_telegram_id=1, bot_id=7654321098,
                             bot_username="b", site_enabled=True)
    await managed.set_site(app, m, "shop.example.ir")
    job_id = await managed.disable_site(app, m)
    assert m.site_domain is None and m.site_state == ""
    job = json.loads((control / "jobs" / f"{job_id}.json").read_text(encoding="utf-8"))
    assert job["action"] == "site_off"


async def test_fold_site_status_reads_the_agent_file(app, session, control):
    m = await managed.create(app, session, token=TOKEN, admin_telegram_id=1, bot_id=7654321098,
                             bot_username="b", site_enabled=True)
    m.site_domain, m.site_state = "shop.example.ir", "pending"
    (control / "sites-status").mkdir(parents=True, exist_ok=True)
    (control / "sites-status" / f"{m.slug}.json").write_text(json.dumps(
        {"state": "ok", "domain": "shop.example.ir", "issuer": "R11", "until": "Feb 1 2027"}
    ), encoding="utf-8")

    managed.fold_site_status(app, m)
    assert m.site_state == "ok" and m.site_domain == "shop.example.ir"
    assert "R11" in (m.site_message or "")


async def test_fold_site_status_keeps_pending_over_a_stale_empty_file(app, session, control):
    m = await managed.create(app, session, token=TOKEN, admin_telegram_id=1, bot_id=7654321098,
                             bot_username="b", site_enabled=True)
    m.site_domain, m.site_state = "shop.example.ir", "pending"
    (control / "sites-status").mkdir(parents=True, exist_ok=True)
    (control / "sites-status" / f"{m.slug}.json").write_text(json.dumps({"state": "", "domain": ""}), encoding="utf-8")
    managed.fold_site_status(app, m)
    assert m.site_state == "pending"  # a just-submitted request is not wiped by an empty file


async def test_apply_site_result_folds_success_and_failure(app, session, control):
    m = await managed.create(app, session, token=TOKEN, admin_telegram_id=1, bot_id=7654321098,
                             bot_username="b", site_enabled=True)
    await managed.apply_site_result(app, m, {"ok": True, "site": "site=ok domain=shop.ir issuer=R11 until=Feb 1"})
    assert m.site_state == "ok" and "R11" in (m.site_message or "")

    await managed.apply_site_result(app, m, {"ok": False, "error": "could not build the website image"})
    assert m.site_state == "error" and "website image" in (m.site_message or "")
