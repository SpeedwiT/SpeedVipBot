"""Wallet: balance, top-up (card-to-card receipt, Zarinpal, NowPayments), invoices list/details, payment return (/start pay_<TXN>). Entry points: MenuCB(action='wallet'), TopupCB.

Owner: feature A.
"""

from __future__ import annotations

from aiogram import Router

from app.filters import IsPrivate

router = Router(name="user.wallet")
router.message.filter(IsPrivate())
router.callback_query.filter(IsPrivate())
