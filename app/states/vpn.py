"""FSM states of the VPN shop (buy, custom plan, test account, renewals).

The order being built lives in the FSM data:
  flow      buy | custom | test | renew
  pid       product id (buy / renew with a plan)       cid   category id (test)
  gb, days  custom plan size                           sid   service id (renew)
  code      applied discount code (order level)        username
  gift_to   recipient user id (optional gift order)    gift_name recipient display label
  nonce     random token of the confirm screen (protects "pay" against stale/double clicks)
  code_for  "p<product id>" — discount applied on a product details screen before the order starts
  disc_back details | confirm — where the discount step returns
"""

from __future__ import annotations

from aiogram.fsm.state import State, StatesGroup


class VpnStates(StatesGroup):
    discount = State()  # waiting for a discount code
    custom_gb = State()  # custom plan: volume
    custom_days = State()  # custom plan: duration
    gift_recipient = State()  # waiting for gift recipient id / @username / forwarded message
    username = State()  # waiting for the service username
    confirm = State()  # the confirm & pay screen is shown
