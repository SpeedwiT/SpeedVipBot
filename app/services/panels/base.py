"""Common interface every VPN panel client implements (Marzban, 3x-ui, Pasarguard).

Contract:
  * All sizes are bytes, all times are timezone-aware UTC datetimes; `None` means unlimited.
  * Methods raise PanelError (with a short English message for logs) on any API/network failure.
  * Clients are cheap to create: `get_client(panel, app)` builds one per call; login tokens are
    cached per panel inside the client module.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.core.context import App
    from app.db.models import Panel


class PanelError(Exception):
    pass


class UserExists(PanelError):
    pass


class UserNotFound(PanelError):
    pass


@dataclass(frozen=True)
class VpnUserSpec:
    username: str
    data_limit_bytes: int | None  # None = unlimited
    expire_at: datetime | None  # None = never
    user_limit: int = 0  # simultaneous devices / IPs; 0 = unlimited (if the panel supports it)
    note: str = ""


@dataclass
class VpnUserInfo:
    username: str
    status: str  # active | disabled | limited | expired | on_hold (panel wording normalised)
    used_bytes: int
    data_limit_bytes: int | None
    expire_at: datetime | None
    sub_url: str | None = None
    links: list[str] = field(default_factory=list)
    panel_ref: str | None = None  # panel-side id (3x-ui client uuid/email)
    online_at: datetime | None = None


class PanelClient(ABC):
    def __init__(self, panel: Panel, app: App) -> None:
        self.panel = panel
        self.app = app

    @abstractmethod
    async def test_connection(self) -> None:
        """Log in and make a harmless read call; raise PanelError if anything is wrong."""

    @abstractmethod
    async def create_user(self, spec: VpnUserSpec) -> VpnUserInfo:
        """Create the user (raise UserExists if the username is taken)."""

    @abstractmethod
    async def get_user(self, username: str, panel_ref: str | None = None) -> VpnUserInfo:
        """Current usage/limits (raise UserNotFound)."""

    @abstractmethod
    async def renew_user(
        self,
        username: str,
        *,
        data_limit_bytes: int | None,
        expire_at: datetime | None,
        reset_usage: bool = True,
        panel_ref: str | None = None,
    ) -> VpnUserInfo:
        """Set new limits (absolute values), optionally reset traffic, and re-enable the user."""

    @abstractmethod
    async def delete_user(self, username: str, panel_ref: str | None = None) -> None:
        """Remove the user (no error if it does not exist)."""


_REGISTRY: dict[str, type[PanelClient]] = {}


def register(panel_type: str):
    def decorator(cls: type[PanelClient]) -> type[PanelClient]:
        _REGISTRY[panel_type] = cls
        return cls

    return decorator


def get_client(panel: Panel, app: App) -> PanelClient:
    # Import the implementations so they register themselves.
    from app.services.panels import marzban, pasarguard, xui  # noqa: F401

    try:
        cls = _REGISTRY[panel.type]
    except KeyError as exc:
        raise PanelError(f"unsupported panel type {panel.type!r}") from exc
    return cls(panel, app)
