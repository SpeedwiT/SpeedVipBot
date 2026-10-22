"""VPN: buy (categories -> plans -> details -> discount -> pay), custom plan FSM, test account, VPN service view (ServiceCB kind='vpn'), renew list (MenuCB action='renew') and VPN renewals. Entry points: MenuCB(action in buy|cat|test|renew).

Owner: feature B2.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsPrivate

router = Router(name="user.vpn")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())
