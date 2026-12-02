"""Updates from the public GitHub releases.

The app checks https://api.github.com/repos/<REPO>/releases/latest at start and every 12 hours. A release carries
WakeelzWiFiMonitor-<version>-win64.zip and a matching .zip.sha256. Installing (packaged .exe only):
download -> check the SHA-256 -> unpack into the data folder -> a small script waits for the app to close, copies the
new program files over the old ones (recordings and settings live elsewhere, see paths.py) and starts it again.
Run from source, the app only says that a new version exists.
"""
from __future__ import annotations

import hashlib
import logging
import os
import re
import shutil
import subprocess
import threading
import time
import zipfile
from pathlib import Path

import requests

from . import __version__
from .paths import APP_DIR, APP_NAME, DATA, EXE_NAME, FROZEN

log = logging.getLogger("wifimon")

REPO = "Hussein-TheDataScienceMan/wakeelz-wifi-monitor"
API = f"https://api.github.com/repos/{REPO}/releases/latest"
PAGE = f"https://github.com/{REPO}/releases/latest"
CHECK_EVERY = 12 * 3600


def _ver(tag: str) -> tuple[int, ...]:
    return tuple(int(x) for x in re.findall(r"\d+", tag)[:3]) or (0,)


class Updater:
    def __init__(self, store):
        self.store = store
        self.lock = threading.Lock()
        self.state = {"version": __version__, "latest": None, "available": False, "notes": "", "url": PAGE,
                      "can_install": FROZEN, "status": "idle", "error": "", "checked": 0}
        self._release: dict | None = None
        self.quit_app = lambda: os._exit(0)  # replaced by the desktop shell with a clean quit

    @property
    def enabled(self) -> bool:
        return self.store.get("update_check", "1") == "1"

    def loop(self, stop_evt: threading.Event):
        stop_evt.wait(30)  # let the app settle first
        while not stop_evt.is_set():
            if self.enabled:
                self.check()
            stop_evt.wait(CHECK_EVERY)

    def check(self) -> dict:
        with self.lock:
            try:
                r = requests.get(API, timeout=15, headers={"Accept": "application/vnd.github+json",
                                                           "User-Agent": f"WakeelzWiFiMonitor/{__version__}"})
                if r.status_code == 404:
                    self.state.update(error="", latest=None, available=False)
                else:
                    r.raise_for_status()
                    rel = r.json()
                    latest = rel.get("tag_name", "").lstrip("v")
                    self._release = rel
                    self.state.update(latest=latest, notes=(rel.get("body") or "")[:2000],
                                      url=rel.get("html_url") or PAGE, error="",
                                      available=_ver(latest) > _ver(__version__))
            except (requests.RequestException, ValueError) as e:
                self.state["error"] = "Couldn't reach GitHub to check for updates."
                log.info("update check failed: %s", e)
            self.state["checked"] = time.time()
            return dict(self.state)

    def _asset(self, suffix: str) -> dict | None:
        for a in (self._release or {}).get("assets", []):
            if a.get("name", "").endswith(suffix):
                return a
        return None

    def install(self) -> dict:
        """Download, verify and stage the new version, then restart into it. Returns only on failure."""
        if not FROZEN:
            raise RuntimeError("This copy runs from source code. Update it with git pull instead.")
        if not self.state["available"]:
            raise RuntimeError("No newer version to install.")
        zip_a, sum_a = self._asset("-win64.zip"), self._asset("-win64.zip.sha256")
        if not zip_a or not sum_a:
            raise RuntimeError("That release has no Windows download yet.")
        if not os.access(APP_DIR, os.W_OK):
            raise RuntimeError(f"The app's folder ({APP_DIR}) can't be written to. Move the app to a folder you own, "
                               "or download the new version from the website.")
        self.state.update(status="downloading", error="")
        work = DATA / "update"
        shutil.rmtree(work, ignore_errors=True)
        work.mkdir(parents=True)
        try:
            want = requests.get(sum_a["browser_download_url"], timeout=30).text.split()[0].lower()
            zpath = work / zip_a["name"]
            h = hashlib.sha256()
            with requests.get(zip_a["browser_download_url"], timeout=60, stream=True) as r:
                r.raise_for_status()
                with open(zpath, "wb") as f:
                    for chunk in r.iter_content(1 << 20):
                        f.write(chunk)
                        h.update(chunk)
            if h.hexdigest() != want:
                raise RuntimeError("The download was damaged (checksum mismatch). Nothing was changed; try again later.")
            self.state["status"] = "installing"
            new = work / "new"
            with zipfile.ZipFile(zpath) as z:
                for name in z.namelist():  # refuse paths that would land outside the folder
                    if name.startswith(("/", "\\")) or ".." in Path(name).parts:
                        raise RuntimeError("The download contains unsafe file paths. Nothing was changed.")
                z.extractall(new)
            exe = next(new.rglob(EXE_NAME), None)
            if exe is None or not (exe.parent / "_internal").is_dir():
                raise RuntimeError("The download doesn't contain the app. Nothing was changed.")
            src = exe.parent
            script = work / "apply-update.cmd"
            # Only our own files are replaced: the exe and the _internal folder. Nothing else in APP_DIR is touched.
            # full paths: another find.exe (e.g. Git's) earlier in PATH would end the wait too early
            sysdir = r"%SystemRoot%\System32"
            pid = os.getpid()
            script.write_text("\r\n".join([
                "@echo off",
                ":wait",
                f'"{sysdir}\\tasklist.exe" /FI "PID eq {pid}" | "{sysdir}\\find.exe" "{pid}" >nul && '
                f'("{sysdir}\\timeout.exe" /t 1 /nobreak >nul & goto wait)',
                f'"{sysdir}\\robocopy.exe" "{src / "_internal"}" "{APP_DIR / "_internal"}" '
                '/MIR /R:5 /W:1 /NFL /NDL /NJH /NJS >nul',
                f'copy /Y "{src / EXE_NAME}" "{APP_DIR / EXE_NAME}" >nul',
                f'start "" "{APP_DIR / EXE_NAME}"',
            ]) + "\r\n", encoding="utf-8")
            subprocess.Popen(["cmd", "/c", str(script)], cwd=str(work),
                             creationflags=subprocess.CREATE_NO_WINDOW | subprocess.CREATE_NEW_PROCESS_GROUP)
        except Exception as e:
            self.state.update(status="idle", error=str(e) if isinstance(e, RuntimeError) else
                              "The update couldn't be downloaded. Nothing was changed; try again later.")
            log.exception("update failed")
            raise RuntimeError(self.state["error"]) from e
        log.info("update to %s staged; restarting", self.state["latest"])
        self.state["status"] = "restarting"
        threading.Timer(1.0, self.quit_app).start()
        return dict(self.state)


__all__ = ["Updater", "APP_NAME"]
