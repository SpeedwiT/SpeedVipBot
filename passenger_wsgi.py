"""Direct Phusion Passenger / Application Manager WSGI entrypoint for SpeediT (SpeedVipBot).

Note: On CloudLinux cPanel "Setup Python App", prefer setting:
  - Application startup file: `app/wsgi.py`
  - Application Entry point:  `application`
so CloudLinux's generated `passenger_wsgi.py` calls `app/wsgi.py` cleanly without recursion.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from app.wsgi import _BRIDGE, _RuntimeBridge, application  # noqa: E402, F401
