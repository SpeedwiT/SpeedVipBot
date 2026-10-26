"""The seller (creator) of this bot.

Every installation needs a license code signed with the seller's private key (Ed25519). Only the public
key lives here, so nobody else can make valid codes. The seller's own installation sets the private key
as LICENSE_SIGNING_KEY in .env: it then runs without a license and gets the creator panel (issue license
codes, sell them, creator login tokens).
"""

from __future__ import annotations

# Ed25519 public key (raw 32 bytes, url-safe base64) of the seller.
VENDOR_PUBLIC_KEY = "8d2m8tNj-64Ea1OedeUDWPF8xJ97tif27ZhJwdyB1_Y"

# Username (without @) of the seller's own bot, which sells licenses through the link
# https://t.me/<VENDOR_BOT>?start=bl_<bot id>. Empty: customers are told to contact the seller.
VENDOR_BOT = ""

# Default address of the seller's license server for bots installed without the license installer
# (the installer writes LICENSE_SERVER into .env). Empty: such bots accept only codes made for their bot ID.
VENDOR_SERVER = ""
