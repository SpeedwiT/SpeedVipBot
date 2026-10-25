"""Shared panel helpers: conversions, error text, auth cache, registry."""

from __future__ import annotations

import ssl
from datetime import UTC, datetime, timedelta, timezone
from pathlib import Path

import pytest

from app.db.enums import PanelType
from app.services.panels import _common
from app.services.panels._common import (
    Response,
    absolute_url,
    auth_key,
    error_detail,
    from_ms,
    from_unix,
    int_list,
    jwt_expiry,
    normalize_status,
    parse_datetime,
    to_ms,
    to_unix,
)
from app.services.panels.base import NotSupported, PanelError, get_client
from app.services.panels.marzban import MarzbanClient
from app.services.panels.pasarguard import PasarguardClient
from app.services.panels.xui import XuiClient
from tests.factories import make_panel
from tests.test_panels_fakes import fake_jwt


def self_signed_context(tmp_path: Path) -> ssl.SSLContext:
    """Server-side TLS context with a fresh self-signed certificate for 127.0.0.1."""
    import ipaddress

    from cryptography import x509
    from cryptography.hazmat.primitives import hashes, serialization
    from cryptography.hazmat.primitives.asymmetric import ec
    from cryptography.x509.oid import NameOID

    key = ec.generate_private_key(ec.SECP256R1())
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "127.0.0.1")])
    now = datetime.now(UTC)
    cert = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(x509.random_serial_number())
        .not_valid_before(now - timedelta(days=1))
        .not_valid_after(now + timedelta(days=30))
        .add_extension(x509.SubjectAlternativeName([x509.IPAddress(ipaddress.ip_address("127.0.0.1"))]), False)
        .sign(key, hashes.SHA256())
    )
    cert_file, key_file = tmp_path / "cert.pem", tmp_path / "key.pem"
    cert_file.write_bytes(cert.public_bytes(serialization.Encoding.PEM))
    key_file.write_bytes(
        key.private_bytes(serialization.Encoding.PEM, serialization.PrivateFormat.PKCS8, serialization.NoEncryption())
    )
    context = ssl.create_default_context(ssl.Purpose.CLIENT_AUTH)
    context.load_cert_chain(cert_file, key_file)
    return context


def test_time_conversions_are_utc_and_none_means_never():
    moment = datetime(2026, 11, 1, 12, 30, tzinfo=UTC)
    assert to_unix(moment) == 1793536200 and to_ms(moment) == 1793536200000
    assert to_unix(None) == 0 and to_ms(None) == 0
    assert to_unix(datetime(2026, 11, 1, 12, 30)) == 1793536200  # naive = UTC
    tehran = timezone(timedelta(hours=3, minutes=30))
    assert to_unix(datetime(2026, 11, 1, 16, 0, tzinfo=tehran)) == 1793536200
    assert from_unix(1793536200) == moment and from_unix(0) is None and from_unix(None) is None
    assert from_unix(1793536200000) == moment  # milliseconds tolerated
    assert from_ms(1793536200000) == moment and from_ms(-86400000) is None and from_ms(0) is None


def test_parse_datetime_variants():
    moment = datetime(2026, 11, 1, 12, 30, tzinfo=UTC)
    assert parse_datetime("2026-11-01T12:30:00") == moment  # naive ISO = UTC (Marzban)
    assert parse_datetime("2026-11-01T12:30:00Z") == moment  # pydantic (Pasarguard)
    assert parse_datetime("2026-11-01T16:00:00+03:30") == moment
    assert parse_datetime(1793536200) == moment and parse_datetime("1793536200") == moment
    assert parse_datetime(None) is None and parse_datetime("") is None and parse_datetime("garbage") is None
    assert parse_datetime(moment).tzinfo is UTC


def test_status_normalisation_and_int_list():
    assert normalize_status("ACTIVE") == "active"
    assert normalize_status("on-hold") == "on_hold"
    assert normalize_status("weird") == "disabled"
    assert int_list([1, "2", " 3 ", "x", 2, None]) == [1, 2, 3]
    assert int_list(None) == [] and int_list("7") == [7]


async def test_absolute_url(session, app):
    panel = await make_panel(session, app, base_url="https://panel.example.com:8000/", sub_url="https://s.example.com/")
    assert absolute_url("/sub/abc", panel) == "https://s.example.com/sub/abc"
    assert absolute_url("https://x.example.com/sub/abc", panel) == "https://x.example.com/sub/abc"
    assert absolute_url("", panel) is None and absolute_url(None, panel) is None
    panel.sub_url = None
    assert absolute_url("sub/abc", panel) == "https://panel.example.com:8000/sub/abc"


def test_error_detail_formats():
    assert error_detail({"detail": "User not found"}) == "User not found"
    validation = {"detail": [{"loc": ["body", "password"], "msg": "Value error, Password must be at least 12"}]}
    assert error_detail(validation) == "password: Password must be at least 12"
    assert error_detail({"success": False, "msg": "Duplicate email: x"}) == "Duplicate email: x"
    resp = Response("GET", "/x", 500, b"<html><body>oops</body></html>", "text/html")
    assert resp.detail() == "" and "HTTP 500" in str(resp.error())
    with pytest.raises(PanelError, match="HTML page"):
        resp.json()


def test_jwt_expiry():
    token = fake_jwt("admin", ttl=3600)
    assert abs(jwt_expiry(token) - (datetime.now(UTC).timestamp() + 3600)) < 5
    assert jwt_expiry("not-a-jwt") is None


async def test_auth_key_changes_when_panel_is_edited(session, app):
    panel = await make_panel(session, app)
    key = auth_key(panel)
    panel.password_enc = app.cipher.encrypt("new password")
    assert auth_key(panel) != key
    panel.base_url = "https://other.example.com"
    assert auth_key(panel)[2] == "https://other.example.com"


async def test_registry_and_not_supported(session, app):
    clients = {}
    for kind in PanelType:
        panel = await make_panel(session, app, type=kind.value, name=kind.value)
        clients[kind] = get_client(panel, app)
    assert isinstance(clients[PanelType.MARZBAN], MarzbanClient)
    assert isinstance(clients[PanelType.PASARGUARD], PasarguardClient)
    assert isinstance(clients[PanelType.XUI], XuiClient)
    with pytest.raises(NotSupported):
        await clients[PanelType.XUI].create_admin("x", "y")
    with pytest.raises(NotSupported):
        await clients[PanelType.XUI].delete_admin("x")
    bad = await make_panel(session, app, type="hiddify")
    with pytest.raises(PanelError, match="unsupported panel type"):
        get_client(bad, app)


async def test_undecryptable_password_is_a_panel_error(session, app):
    panel = await make_panel(session, app, base_url="http://127.0.0.1:1")
    panel.password_enc = "garbage-not-fernet"
    with pytest.raises(PanelError, match="decrypt"):
        await get_client(panel, app).test_connection()


def test_clear_cache():
    _common.store_auth(("k",), _common.AuthState(token="t", expires_at=1e18))
    assert _common.cached_auth(("k",)) is not None
    _common.clear_cache()
    assert _common.cached_auth(("k",)) is None


async def test_malformed_payload_becomes_panel_error(session, app):
    from tests.test_panels_fakes import FakeMarzban

    fake = FakeMarzban()
    await fake.start()
    try:
        client = get_client(await make_panel(session, app, base_url=fake.url), app)
        fake.fail_once("GET", "/api/system", 200, '{"version": "0.8", "cpu_usage": "lots"}', "application/json")
        with pytest.raises(PanelError, match="unexpected response"):
            await client.system_status()
    finally:
        await fake.close()
