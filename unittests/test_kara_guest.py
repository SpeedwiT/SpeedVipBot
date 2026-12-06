"""The KARA app's guest pass and the token rules it depends on.

These tests need neither PostgreSQL nor Redis: they cover the token rules, which is
where the guest flow was broken. A guest pass is a valid token but not a user token, so
the endpoints that must stay closed for a guest have to check the *kind* of the token,
not just its signature.

They live outside `tests/` on purpose: the session-wide conftest there trims the
database before every test, so a test that only exercises pure logic cannot live under
it.
"""

from __future__ import annotations

import pytest

from app.services.kara import auth as kara_auth


SECRET = "test-secret-for-the-kara-token-codec"


def _codec() -> kara_auth.TokenCodec:
    return kara_auth.TokenCodec(SECRET)


def test_a_user_token_verifies_as_a_user():
    issued = _codec().issue(42)
    assert _codec().verify(issued.token, "user") == 42


def test_a_guest_pass_is_not_a_user_token():
    """This is the rule the guest flow depends on.

    A guest pass signs correctly but is not a user, so `verify(token, "user")` must
    refuse it. If this ever stops holding, every account-only endpoint would quietly
    open up to a guest.
    """
    issued = _codec().issue(0, "guest")
    with pytest.raises(kara_auth.AuthError):
        _codec().verify(issued.token, "user")


def test_a_guest_pass_verifies_as_a_guest():
    issued = _codec().issue(0, "guest")
    assert _codec().verify(issued.token, "guest") == 0


def test_a_user_token_is_not_a_guest_token():
    issued = _codec().issue(42)
    with pytest.raises(kara_auth.AuthError):
        _codec().verify(issued.token, "guest")


def test_a_token_signed_with_another_secret_is_refused():
    other = kara_auth.TokenCodec("a-different-secret")
    issued = other.issue(42)
    with pytest.raises(kara_auth.AuthError):
        _codec().verify(issued.token, "user")


def test_a_tampered_token_is_refused():
    issued = _codec().issue(42)
    body, signature = issued.token.split(".", 1)
    with pytest.raises(kara_auth.AuthError):
        _codec().verify(f"{body}x.{signature}", "user")


def test_a_garbage_token_is_refused():
    for token in ("", "not-a-token", "a.b.c", "...."):
        with pytest.raises(kara_auth.AuthError):
            _codec().verify(token, "user")


def test_an_expired_token_is_refused():
    issued = _codec().issue(42, ttl=-10)
    with pytest.raises(kara_auth.AuthError):
        _codec().verify(issued.token, "user")


def test_two_guest_passes_issued_in_the_same_second_differ():
    """A nonce keeps the passes unique.

    Without it, two guests arriving in the same second would get the same token, and
    one would be able to read the other's session.
    """
    first = _codec().issue(0, "guest", nonce="a")
    second = _codec().issue(0, "guest", nonce="b")
    assert first.token != second.token


# --------------------------------------------------------------------------------
# The dependency that lets the public listings work for a guest.
# --------------------------------------------------------------------------------


class _FakeSession:
    """Just enough of a session for `optional_user`: it looks a user up by id."""

    def __init__(self, users: dict[int, object]) -> None:
        self.users = users

    async def get(self, model: object, user_id: int):
        return self.users.get(user_id)


class _FakeUser:
    def __init__(self, id: int) -> None:
        self.id = id


def _patch_codec(monkeypatch: pytest.MonkeyPatch, codec: kara_auth.TokenCodec) -> None:
    monkeypatch.setattr("web.routers.kara_api._codec", lambda: codec)


async def test_optional_user_accepts_a_signed_in_user(monkeypatch: pytest.MonkeyPatch):
    from web.routers import kara_api

    codec = _codec()
    _patch_codec(monkeypatch, codec)
    issued = codec.issue(7)

    user = await kara_api.optional_user(
        f"Bearer {issued.token}", session=_FakeSession({7: _FakeUser(7)})
    )

    assert user is not None
    assert user.id == 7


async def test_optional_user_accepts_a_guest_pass_and_returns_nobody(monkeypatch: pytest.MonkeyPatch):
    """A guest pass is a real token, but there is no user behind it.

    The listings use this to stay open for a guest: the ads load, and the guest simply
    has no favourites of their own.
    """
    from web.routers import kara_api

    codec = _codec()
    _patch_codec(monkeypatch, codec)
    issued = codec.issue(0, "guest")

    user = await kara_api.optional_user(
        f"Bearer {issued.token}", session=_FakeSession({})
    )

    assert user is None


async def test_optional_user_with_no_token_returns_nobody(monkeypatch: pytest.MonkeyPatch):
    from web.routers import kara_api

    _patch_codec(monkeypatch, _codec())

    assert await kara_api.optional_user(None, session=_FakeSession({})) is None
    assert await kara_api.optional_user("", session=_FakeSession({})) is None


async def test_optional_user_with_a_broken_token_returns_nobody(monkeypatch: pytest.MonkeyPatch):
    """A bad token is not an error here — it just means "signed in as nobody"."""
    from web.routers import kara_api

    _patch_codec(monkeypatch, _codec())

    assert await kara_api.optional_user(
        "Bearer garbage", session=_FakeSession({})
    ) is None
