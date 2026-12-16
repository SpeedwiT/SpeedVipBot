"""Common interface every VPN panel client implements (Marzban, 3x-ui, Pasarguard, HMPanel).

Contract:
  * All sizes are bytes, all times are timezone-aware UTC datetimes; `None` means unlimited.
  * Methods raise PanelError (with a short English message for logs) on any API/network failure.
  * Clients are cheap to create: `get_client(panel, app)` builds one per call; login tokens are
    cached per panel inside the client module.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import datetime
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from app.core.context import App
    from app.db.models import Panel


class PanelError(Exception):
    pass


class UserExists(PanelError):
    pass


class UserNotFound(PanelError):
    pass


class PanelTimeout(PanelError):
    """The panel did not answer in time: the request may still have been carried out."""


class NotSupported(PanelError):
    """The panel type has no API for this operation (e.g. admin accounts on 3x-ui)."""


@dataclass(frozen=True)
class VpnUserSpec:
    username: str
    data_limit_bytes: int | None  # None = unlimited
    expire_at: datetime | None  # None = never
    user_limit: int = 0  # simultaneous devices / IPs; 0 = unlimited (if the panel supports it)
    note: str = ""
    # Panel-specific hints (e.g. `nova_delivery: openvpn | xray | wireguard`) — frozen dataclass,
    # so wrap in `types.MappingProxyType` when passing a non-empty value to keep it immutable.
    extras: Mapping[str, Any] = field(default_factory=dict)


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


@dataclass
class PanelStatus:
    """Server/panel health for the admin "panel status" screen. Unknown values are None."""

    version: str | None = None
    cpu_cores: int | None = None
    cpu_percent: float | None = None
    mem_used: int | None = None  # bytes
    mem_total: int | None = None  # bytes
    disk_used: int | None = None  # bytes
    disk_total: int | None = None  # bytes
    uptime_seconds: int | None = None
    users_total: int | None = None
    users_active: int | None = None
    users_online: int | None = None
    traffic_up: int | None = None  # bytes since panel start / total, as reported
    traffic_down: int | None = None
    core_running: bool | None = None  # xray/core state
    extra: dict[str, str] = field(default_factory=dict)  # anything else worth showing (label -> value)


@dataclass(frozen=True)
class InboundInfo:
    """An inbound / proxy group the panel offers (used when adding a panel to choose where users go)."""

    id: str  # 3x-ui inbound id, Marzban inbound tag, Pasarguard group id (as string)
    name: str  # remark / tag / group name
    protocol: str | None = None
    port: int | None = None


@dataclass(frozen=True)
class AdminAccount:
    """A panel admin account created for a reseller (automatic reseller delivery)."""

    username: str
    password: str
    login_url: str  # panel dashboard URL the reseller logs into
    data_limit_bytes: int | None = None
    users_limit: int | None = None


@dataclass(frozen=True)
class AdminUsage:
    """Live state of a reseller's admin account on the panel (None = the panel does not report it)."""

    used_bytes: int | None = None  # traffic used by the reseller's users
    data_limit_bytes: int | None = None  # None = no limit on the panel
    users_total: int | None = None
    users_active: int | None = None
    users_limit: int | None = None  # None = no limit on the panel
    expire_at: datetime | None = None
    disabled: bool = False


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

    async def set_user_enabled(self, username: str, enabled: bool, *, panel_ref: str | None = None) -> None:
        """Enable or temporarily disable a VPN user without resetting usage or expiry."""
        raise NotSupported(f"{self.panel.type} panels do not support toggling user status")

    async def list_users(
        self, *, offset: int = 0, limit: int = 15, search: str = ""
    ) -> tuple[list[VpnUserInfo], int]:
        """List/search users directly on the panel. Returns (page_items, total_count)."""
        raise NotSupported(f"{self.panel.type} panels do not support listing users")

    async def reset_user_traffic(self, username: str, *, panel_ref: str | None = None) -> VpnUserInfo:
        """Reset a user's consumed traffic to 0 without changing limits or expiry."""
        raise NotSupported(f"{self.panel.type} panels do not support resetting traffic")

    async def create_inbound(
        self,
        *,
        protocol: str,
        port: int,
        remark: str,
        network: str = "tcp",
        security: str = "none",
    ) -> InboundInfo:
        """Create a new inbound on the panel."""
        raise NotSupported(f"{self.panel.type} panels do not support creating inbounds via API")

    async def update_inbound(
        self,
        inbound_id: str,
        *,
        remark: str | None = None,
        port: int | None = None,
        enable: bool | None = None,
    ) -> InboundInfo:
        """Edit an existing inbound on the panel."""
        raise NotSupported(f"{self.panel.type} panels do not support editing inbounds via API")

    async def delete_inbound(self, inbound_id: str) -> None:
        """Delete an inbound from the panel."""
        raise NotSupported(f"{self.panel.type} panels do not support deleting inbounds via API")

    @abstractmethod
    async def system_status(self) -> PanelStatus:
        """CPU / RAM / users / traffic of the panel server (for the admin panel-status menu)."""

    @abstractmethod
    async def list_inbounds(self, *, include_all: bool = False) -> list[InboundInfo]:
        """Inbounds / groups available on the panel (fetched when an admin adds or edits a panel)."""

    async def create_admin(
        self,
        username: str,
        password: str,
        *,
        data_limit_bytes: int | None = None,
        users_limit: int | None = None,
        expire_at: datetime | None = None,
    ) -> AdminAccount:
        """Create a non-sudo admin (reseller) account. Raise NotSupported where the panel can't.
        `expire_at` is applied by panels that support admin expiry (HMPanel); others ignore it."""
        raise NotSupported(f"{self.panel.type} panels have no admin-account API")

    async def delete_admin(self, username: str) -> None:
        raise NotSupported(f"{self.panel.type} panels have no admin-account API")

    async def admin_usage(self, username: str) -> AdminUsage:
        """Traffic / users of a reseller admin account. Raise UserNotFound when it is gone."""
        raise NotSupported(f"{self.panel.type} panels have no admin-account API")


_REGISTRY: dict[str, type[PanelClient]] = {}


def register(panel_type: str):
    def decorator(cls: type[PanelClient]) -> type[PanelClient]:
        _REGISTRY[panel_type] = cls
        return cls

    return decorator


def get_client(panel: Panel, app: App) -> PanelClient:
    # Import the implementations so they register themselves.
    from app.services.panels import hmpanel, marzban, nova, pasarguard, xui  # noqa: F401

    try:
        cls = _REGISTRY[panel.type]
    except KeyError as exc:
        raise PanelError(f"unsupported panel type {panel.type!r}") from exc
    return cls(panel, app)
