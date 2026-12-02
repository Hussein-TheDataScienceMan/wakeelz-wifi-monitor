"""Desktop shell: recorder + local API in the background, dashboard in a native window, icon in the tray.

Run:  pythonw -m wifimon            (opens the window)
      pythonw -m wifimon --hidden   (tray only; used at logon)
Closing the window hides it; recording continues until Quit from the tray.
"""
from __future__ import annotations

import logging
import os
import socket
import subprocess
import sys
import threading
from logging.handlers import RotatingFileHandler
from pathlib import Path

from .collector import Collector
from .paths import APP_DIR, APP_NAME, DATA, FROZEN, WEB
from .server import create_app
from .store import Store
from .updater import Updater

PORT = 8765
_PROGRAMS = Path(os.environ.get("APPDATA", "")) / r"Microsoft\Windows\Start Menu\Programs"
STARTUP_LNK = _PROGRAMS / "Startup" / f"{APP_NAME}.lnk"
START_MENU_LNK = _PROGRAMS / f"{APP_NAME}.lnk"
OLD_LNKS = [_PROGRAMS / "Startup" / "Wi-Fi Monitor.lnk", _PROGRAMS / "Wi-Fi Monitor.lnk"]  # before the rename
APP_ID = "Wakeelz.WiFiMonitor"
ICON = WEB / "icon.ico"


def _setup_logging():
    DATA.mkdir(exist_ok=True)
    h = RotatingFileHandler(DATA / "wifimon.log", maxBytes=1_000_000, backupCount=2, encoding="utf-8")
    h.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    root.addHandler(h)
    logging.getLogger("werkzeug").setLevel(logging.WARNING)


def _already_running() -> bool:
    try:
        socket.create_connection(("127.0.0.1", PORT), timeout=0.5).close()
        return True
    except OSError:
        return False


# ---------- autostart ----------
def _pythonw() -> str:
    exe = Path(sys.executable)
    if FROZEN:
        return str(exe)
    w = exe.with_name("pythonw.exe")
    return str(w if w.exists() else exe)


def _args(extra: str = "") -> str:
    """Shortcut arguments: the .exe needs none, a source install runs the module."""
    return extra if FROZEN else f"-m wifimon {extra}".strip()


def autostart_get() -> bool:
    return STARTUP_LNK.exists()


def _make_shortcut(lnk: Path, args: str):
    ps = (
        "$s=(New-Object -ComObject WScript.Shell).CreateShortcut($env:LNK);"
        "$s.TargetPath=$env:TGT;$s.Arguments=$env:ARGS;$s.WorkingDirectory=$env:WD;"
        "$s.IconLocation=$env:ICO;$s.Description=$env:DESC;$s.Save()"
    )
    env = {**os.environ, "LNK": str(lnk), "TGT": _pythonw(), "ARGS": args, "WD": str(APP_DIR), "ICO": str(ICON),
           "DESC": APP_NAME}
    subprocess.run(["powershell", "-NoProfile", "-Command", ps], env=env, check=True,
                   creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))


def autostart_set(on: bool):
    if not on:
        STARTUP_LNK.unlink(missing_ok=True)
        return
    _make_shortcut(STARTUP_LNK, _args("--hidden"))


# ---------- tray icon ----------
def _tray_image(state: str):
    from .icon import draw
    return draw(64, state)


def _set_app_id():
    """Own taskbar identity, so Windows shows our icon instead of Python's."""
    import ctypes
    try:
        ctypes.windll.shell32.SetCurrentProcessExplicitAppUserModelID(APP_ID)
    except Exception:
        pass


def _apply_window_icon(title: str, tries: int = 50):
    import ctypes
    import time
    u = ctypes.windll.user32
    u.FindWindowW.restype = ctypes.c_void_p
    u.LoadImageW.restype = ctypes.c_void_p
    u.LoadImageW.argtypes = [ctypes.c_void_p, ctypes.c_wchar_p, ctypes.c_uint, ctypes.c_int, ctypes.c_int, ctypes.c_uint]
    u.SendMessageW.argtypes = [ctypes.c_void_p, ctypes.c_uint, ctypes.c_void_p, ctypes.c_void_p]
    for _ in range(tries):
        hwnd = u.FindWindowW(None, title)
        if hwnd:
            big = u.LoadImageW(None, str(ICON), 1, 256, 256, 0x10)    # IMAGE_ICON, LR_LOADFROMFILE
            small = u.LoadImageW(None, str(ICON), 1, 16, 16, 0x10)
            u.SendMessageW(hwnd, 0x80, 1, big)     # WM_SETICON, ICON_BIG
            u.SendMessageW(hwnd, 0x80, 0, small)   # ICON_SMALL
            return
        time.sleep(0.2)


def main():
    _setup_logging()
    hidden = "--hidden" in sys.argv
    if _already_running():
        # second launch: just show the existing window
        try:
            import urllib.request
            urllib.request.urlopen(f"http://127.0.0.1:{PORT}/api/_show", data=b"", timeout=2)
        except Exception:
            pass
        return

    _set_app_id()
    if OLD_LNKS[0].exists():  # renamed app: move the logon shortcut to the new name
        try:
            _make_shortcut(STARTUP_LNK, _args("--hidden"))
            OLD_LNKS[0].unlink()
        except Exception:
            logging.exception("could not rename the logon shortcut")
    if not START_MENU_LNK.exists():
        try:
            _make_shortcut(START_MENU_LNK, _args())
            OLD_LNKS[1].unlink(missing_ok=True)
        except Exception:
            logging.exception("could not create the Start Menu shortcut")
    store = Store(DATA / "wifimon.db")
    col = Collector(store)
    col.autostart_get = autostart_get
    col.autostart_set = autostart_set
    if store.get("autostart_initialised") != "1":
        try:
            autostart_set(True)  # records whenever the laptop is on, as asked; switchable in Settings/tray
        except Exception:
            logging.exception("could not create the logon shortcut")
        store.set("autostart_initialised", "1")
    col.start()
    col.updater = Updater(store)
    threading.Thread(target=col.updater.loop, args=(col.stop_evt,), daemon=True, name="updates").start()

    app = create_app(col)
    import webview
    import pystray

    window_holder: dict = {}

    def show_window():
        w = window_holder.get("w")
        if w is None:
            return
        w.show()
        w.restore()

    @app.post("/api/_show")
    def _show():
        show_window()
        return {"ok": True}

    threading.Thread(target=lambda: app.run(host="127.0.0.1", port=PORT, threaded=True, use_reloader=False),
                     daemon=True, name="http").start()

    # tray
    def on_open(icon, item):
        show_window()

    def on_pause(icon, item):
        col.set_paused(not col.paused)
        icon.icon = _tray_image("paused" if col.paused else "ok")
        icon.update_menu()

    def on_autostart(icon, item):
        autostart_set(not autostart_get())
        icon.update_menu()

    quitting = threading.Event()

    def on_quit(icon, item):
        quitting.set()
        col.stop()
        icon.stop()
        w = window_holder.get("w")
        if w:
            w.destroy()

    menu = pystray.Menu(
        pystray.MenuItem(f"Open {APP_NAME}", on_open, default=True),
        pystray.MenuItem(lambda i: "Resume recording" if col.paused else "Pause recording", on_pause),
        pystray.MenuItem("Start when I log in", on_autostart, checked=lambda i: autostart_get()),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Quit", on_quit),
    )
    icon = pystray.Icon("wifimon", _tray_image("paused" if col.paused else "ok"), APP_NAME, menu)
    col.notify = lambda title, msg: icon.notify(msg, title)

    def quit_for_update():
        on_quit(icon, None)
        threading.Timer(8, lambda: os._exit(0)).start()  # the update script waits for this process to end
    col.updater.quit_app = quit_for_update
    icon.run_detached()

    w = webview.create_window(APP_NAME, f"http://127.0.0.1:{PORT}/", width=1320, height=860, min_size=(980, 640),
                              hidden=hidden, background_color="#16191C", text_select=True)
    window_holder["w"] = w

    def on_closing():
        if quitting.is_set():
            return True
        w.hide()  # keep recording in the tray
        return False

    w.events.closing += on_closing
    webview.start(_apply_window_icon, (APP_NAME,), private_mode=False, storage_path=str(DATA / "webview"))
    col.stop()
    icon.stop()


if __name__ == "__main__":
    main()
