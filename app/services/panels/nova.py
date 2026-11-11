"""Nova-X Panel client (https://github.com/NOVA-X-PANEL/NOVA-X-PANEL).

Nova-X Panel is a 3x-ui v3 fork plus bolted-on OpenVPN and AmneziaWG plugins. The 3x-ui API is
unchanged, so VLESS/VMess/Trojan/WireGuard inbounds flow through the existing XuiClient as-is.
On top of that the panel exposes an OpenVPN plugin under `/panel/api/openvpn/*`:

- `POST /panel/api/openvpn/client/add` ``{"name", "password", "totalGB", "expiryTime", "limitIp"}``
- `POST /panel/api/openvpn/client/update` (same shape)
- `POST /panel/api/openvpn/client/reset` ``{"name"}``
- `POST /panel/api/openvpn/client/del` ``{"name"}``
- `GET  /panel/api/openvpn/client/config?client=<name>&raw=true` → ``{"config", "filename"}``

Sales-only: NOVA is deliberately kept out of `AUTO_PANEL_TYPES` (reseller delivery) because the
panel has no admin-account API.

When the panel is configured with ``settings["openvpn_enabled"] = True`` the Nova client:

* adds a mirror OpenVPN client right after the regular (xray) one succeeds,
* fetches the full ``.ovpn`` config bytes, and
* attaches it to the ``VpnAccount.links`` list with a special ``file:`` marker that the VPN
  delivery handler turns into a Telegram document for the buyer.
"""

from __future__ import annotations

import base64
import contextlib
import logging
from datetime import datetime, timezone
from typing import Any

from app.services.panels.base import PanelError, UserNotFound, VpnUserInfo, VpnUserSpec, register
from app.services.panels.xui import XuiClient

logger = logging.getLogger(__name__)

OPENVPN_FILE_PREFIX = "file:openvpn:"
"""Marker on a ``VpnAccount.links[]`` entry. Full form: ``file:openvpn:<name>.ovpn;base64,<...>``.
The delivery handler reads this and sends the config as a Telegram document."""


def pack_openvpn_file(name: str, config: str) -> str:
    """Encode an .ovpn body so it can safely ride inside `VpnAccount.links[]`."""
    encoded = base64.b64encode(config.encode("utf-8")).decode("ascii")
    safe = (name or "nova").strip().replace("/", "_").replace("\\", "_") or "nova"
    return f"{OPENVPN_FILE_PREFIX}{safe}.ovpn;base64,{encoded}"


def unpack_openvpn_file(link: str) -> tuple[str, bytes] | None:
    """Reverse of `pack_openvpn_file`. Returns `(filename, bytes)` or None if `link` isn't one of ours."""
    if not link.startswith(OPENVPN_FILE_PREFIX):
        return None
    try:
        tail = link[len(OPENVPN_FILE_PREFIX):]
        filename, _, payload = tail.partition(";base64,")
        if not filename or not payload:
            return None
        return filename, base64.b64decode(payload, validate=True)
    except (ValueError, TypeError):
        return None


@register("nova")
class NovaClient(XuiClient):
    """3x-ui-compatible client with Nova's OpenVPN plugin bolted on."""

    # ----- helpers ----------------------------------------------------------------

    def _openvpn_enabled(self) -> bool:
        """The admin opts into OpenVPN mirroring per panel (Panel.settings['openvpn_enabled'])."""
        settings = self.panel.settings or {}
        return bool(settings.get("openvpn_enabled"))

    @staticmethod
    def _expiry_ms(spec: VpnUserSpec | None, info: VpnUserInfo | None = None) -> int:
        """Nova expects `expiryTime` in Unix milliseconds. 0 = never expires."""
        when = (spec.expire_at if spec else None) or (info.expire_at if info else None)
        if when is None:
            return 0
        if when.tzinfo is None:
            when = when.replace(tzinfo=timezone.utc)
        return int(when.timestamp() * 1000)

    @staticmethod
    def _total_gb(spec: VpnUserSpec | None, info: VpnUserInfo | None = None) -> int:
        """Nova expects a GB integer. 0 = unlimited."""
        limit = (spec.data_limit_bytes if spec else None) if spec else None
        if limit is None and info is not None:
            limit = info.data_limit_bytes
        if not limit:
            return 0
        return max(1, int(limit // (1024 ** 3)))

    async def _openvpn_add(self, spec: VpnUserSpec, *, password: str) -> None:
        body = {
            "name": spec.username,
            "password": password,
            "totalGB": self._total_gb(spec),
            "expiryTime": self._expiry_ms(spec),
            "limitIp": int(spec.user_limit or 0),
        }
        await self._obj("POST", "/panel/api/openvpn/client/add", "add openvpn client", json_body=body)

    async def _openvpn_del(self, username: str) -> None:
        with contextlib.suppress(PanelError, UserNotFound):
            await self._obj(
                "POST", "/panel/api/openvpn/client/del", "delete openvpn client",
                json_body={"name": username}, missing_ok=True,
            )

    async def _openvpn_config(self, username: str) -> str | None:
        """Fetch the full .ovpn text (``raw=true`` returns `{"config", "filename"}`).

        Nova's panel builds the profile from the current server settings every time, so there is
        no need to cache it. Returns None (never raises) when the panel does not have an OpenVPN
        profile for this client (e.g. the plugin is off or the client is only an xray user)."""
        obj = await self._obj(
            "GET",
            f"/panel/api/openvpn/client/config?client={username}&raw=true",
            "get openvpn config",
            missing_ok=True,
        )
        if obj is None:
            return None
        if isinstance(obj, dict):
            cfg = obj.get("config") or obj.get("profile")
            if isinstance(cfg, str) and cfg.strip():
                return cfg
        return None

    async def _augment_with_openvpn(self, info: VpnUserInfo, *, password: str | None = None) -> VpnUserInfo:
        """Attach the .ovpn config to `info.links` as a ``file:openvpn:<name>.ovpn;base64,...`` marker.
        Silently returns `info` unchanged if the panel has no profile for this user."""
        config = await self._openvpn_config(info.username)
        if not config:
            return info
        header = []
        if password:
            header.append(f"# username: {info.username}")
            header.append(f"# password: {password}")
            header.append("")  # blank line separates the comment block from the OpenVPN directives
        body = "\n".join(header) + ("\n" if header else "") + config
        link = pack_openvpn_file(info.username, body)
        info.links = [*info.links, link]
        return info

    # ----- overrides --------------------------------------------------------------

    async def create_user(self, spec: VpnUserSpec) -> VpnUserInfo:
        info = await super().create_user(spec)
        if not self._openvpn_enabled():
            return info
        password = (spec.note or "")[:128] or info.panel_ref or ""
        try:
            await self._openvpn_add(spec, password=password)
        except PanelError as exc:
            logger.warning("Nova: xray user %s was created but OpenVPN add failed: %s", spec.username, exc)
            return info
        return await self._augment_with_openvpn(info, password=password)

    async def get_user(self, username: str, panel_ref: str | None = None) -> VpnUserInfo:
        info = await super().get_user(username, panel_ref)
        if not self._openvpn_enabled():
            return info
        return await self._augment_with_openvpn(info)

    async def delete_user(self, username: str, panel_ref: str | None = None) -> None:
        try:
            await super().delete_user(username, panel_ref)
        finally:
            if self._openvpn_enabled():
                await self._openvpn_del(username)

__all__ = ["NovaClient", "OPENVPN_FILE_PREFIX", "pack_openvpn_file", "unpack_openvpn_file"]
