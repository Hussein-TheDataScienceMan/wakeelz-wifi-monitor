"""Where the app's files live.

Run from source (python -m wifimon): everything next to the code, as before: data/ and .env in the project folder.
Packaged .exe (PyInstaller): the program folder holds only program files, so an update can replace it whole;
recordings, settings and the router login live in %LOCALAPPDATA%\\Wakeelz Wi-Fi Monitor.
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

APP_NAME = "Wakeelz Wi-Fi Monitor"
EXE_NAME = "WakeelzWiFiMonitor.exe"

FROZEN = bool(getattr(sys, "frozen", False))
APP_DIR = Path(sys.executable).resolve().parent if FROZEN else Path(__file__).resolve().parent.parent
BUNDLE = Path(getattr(sys, "_MEIPASS", APP_DIR))  # read-only program files (web/)
WEB = BUNDLE / "web"
DATA = (Path(os.environ.get("LOCALAPPDATA") or Path.home()) / APP_NAME) if FROZEN else APP_DIR / "data"
ENV_FILE = DATA / "settings.env" if FROZEN else APP_DIR / ".env"
