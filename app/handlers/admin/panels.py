"""VPN panels (section='panels'): FSM add (name -> type -> address -> user -> password -> API token -> sub URL [-> inbounds]), test connection, edit, toggle, delete.

Owner: feature B3.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsAdmin

router = Router(name="admin.panels")
router.message.filter(IsAdmin())
router.callback_query.filter(IsAdmin())
