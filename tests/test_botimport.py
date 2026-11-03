"""Importing another selling bot's backup (users, wallets, reseller panels) into this bot."""

from __future__ import annotations

from sqlalchemy import func, select

from app.db.models import ResellerAccount, Service, User, WalletTransaction
from app.services import botimport as imp

# A tiny synthetic plain-SQL dump in the shape pg_dump writes (the real sample's schema), no real data.
SAMPLE_SQL = """\
--
COPY public.users (id, telegram_id, name, username, is_blocked, referred_by_id) FROM stdin;
1\t111\tAli Reza\tali_rz\tf\t\\N
2\t222\tZahra\t\\N\tf\t1
3\t333\tBlocked One\tbanned\tt\t\\N
\\.


COPY public.wallets (id, user_id, balance) FROM stdin;
1\t1\t50000.00
2\t2\t0.00
3\t3\t12500.00
\\.


COPY public.reseller_panels (id, user_id, admin_username, panel_url, panel_password, status, data_limit_bytes, expires_at, is_test, panel_provider, created_at) FROM stdin;
7\t1\trs_ali\thttps://p.example.com:2096\tsecretPass\tACTIVE\t107374182400\t2099-01-01 00:00:00+00\tf\tpasarguard\t2026-09-01 19:43:15+00
8\t2\trs_zahra\thttps://p.example.com:2096\tpw2\tDISABLED\t0\t\\N\tf\tpasarguard\t2026-09-02 10:00:00+00
9\t999\torphan\thttps://p.example.com:2096\tpw3\tACTIVE\t0\t\\N\tf\tpasarguard\t2026-09-03 10:00:00+00
\\.
"""


def test_parse_copy_dump_basic():
    tables = imp.parse_copy_dump(SAMPLE_SQL)
    assert {"users", "wallets", "reseller_panels"} <= set(tables)
    assert len(tables["users"]) == 3 and len(tables["reseller_panels"]) == 3
    assert tables["users"][0]["telegram_id"] == "111"
    assert tables["users"][0]["referred_by_id"] is None  # \N -> None
    assert tables["users"][1]["username"] is None
    assert imp.looks_like_reseller_bot(tables)


async def test_import_reseller_bot_maps_users_wallets_panels(session, app):
    tables = imp.parse_copy_dump(SAMPLE_SQL)
    report = await imp.import_backup_tables(session, app, tables)
    await session.commit()

    assert report.users_created == 3
    assert report.balance_credited == 62500  # 50000 + 0 + 12500
    assert report.panels_created == 2  # orphan (tg 999 has no user row) is skipped
    assert report.panels_skipped == 1

    ali = await session.get(User, 111)
    assert ali is not None and ali.full_name == "Ali Reza" and ali.username == "ali_rz"
    assert ali.balance == 50000
    zahra = await session.get(User, 222)
    assert zahra.referred_by == 111  # referral mapped across imported users
    banned = await session.get(User, 333)
    assert banned.is_banned is True and banned.balance == 12500

    # a wallet transaction records the imported credit
    txns = (await session.execute(select(WalletTransaction).where(WalletTransaction.user_id == 111))).scalars().all()
    assert len(txns) == 1 and txns[0].reason == "import" and txns[0].amount == 50000

    # the reseller panel became a Service(reseller) + ResellerAccount with an encrypted password
    svc = (await session.execute(select(Service).where(Service.user_id == 111, Service.kind == "reseller"))).scalar_one()
    assert svc.status == "active" and svc.title == "پنل rs_ali"
    acc = await session.get(ResellerAccount, svc.id)
    assert acc.username == "rs_ali" and acc.panel_url == "https://p.example.com:2096"
    assert app.cipher.decrypt(acc.password_enc) == "secretPass"
    assert acc.notes and "گیگ" in acc.notes

    # the DISABLED panel is imported as expired
    svc2 = (await session.execute(select(Service).where(Service.user_id == 222, Service.kind == "reseller"))).scalar_one()
    assert svc2.status == "expired"


async def test_import_is_idempotent(session, app):
    tables = imp.parse_copy_dump(SAMPLE_SQL)
    await imp.import_backup_tables(session, app, tables)
    await session.commit()
    report2 = await imp.import_backup_tables(session, app, tables)
    await session.commit()

    assert report2.users_created == 0 and report2.users_merged == 3
    assert report2.balance_credited == 0  # not credited twice
    assert report2.panels_created == 0 and report2.panels_skipped == 3

    assert (await session.get(User, 111)).balance == 50000  # unchanged
    assert (await session.scalar(select(func.count()).select_from(ResellerAccount))) == 2


async def test_import_rejects_unknown_backup(session, app):
    import pytest
    with pytest.raises(ValueError):
        await imp.import_backup_tables(session, app, {"some_other_table": []})
