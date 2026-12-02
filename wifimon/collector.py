"""Background recorder: polls the router and the network on fixed intervals and writes to the store."""
from __future__ import annotations

import json
import logging
import re
import socket
import statistics
import subprocess
import threading
from concurrent.futures import ThreadPoolExecutor
import time
from pathlib import Path

import psutil

from . import netprobe, speedtest
from .router import LoginError, RouterError, Unsupported, make_router
from .store import Store

log = logging.getLogger("wifimon")

from .paths import APP_DIR as ROOT, APP_NAME, DATA, ENV_FILE  # noqa: E402  (ROOT kept for older imports)

FAST = 5          # band traffic + who is connected
QUALITY = 10      # pings + router MAC activity table
SLOW = 60         # DSL line, DHCP leases, block list
DISCOVERY = 600   # SSDP, per-device ping, vendor list
OFFLINE_AFTER = 60  # a device missing this long counts as disconnected
SITES_EVERY = 30  # website reachability round (~10 MB of traffic a day in total)
# Real destinations people use; each one leaves the provider's network by its own route,
# so "Google down, Facebook fine" shows up as exactly that.
SITES = [("Google", "www.google.com"), ("YouTube", "www.youtube.com"), ("Facebook", "www.facebook.com"),
         ("WhatsApp", "web.whatsapp.com"), ("Wikipedia", "www.wikipedia.org"), ("Cloudflare", "1.1.1.1"),
         ("Microsoft", "www.microsoft.com"), ("Amazon", "www.amazon.com"), ("GitHub", "github.com"),
         ("ChatGPT", "chatgpt.com"), ("Claude", "claude.ai"), ("Gemini", "gemini.google.com")]


def settling(stamps: list[float], gap: float = 60, settle: float = 60) -> list[tuple[float, float]]:
    """(start, end) spans right after each recording gap (laptop asleep/off, app paused/started).
    Wi-Fi takes about a minute to come back, so samples there measure the laptop waking up, not the connection."""
    return [(b, b + settle) for a, b in zip(stamps, stamps[1:]) if b - a > gap]


def in_spans(ts: float, spans) -> bool:
    return any(a <= ts < b for a, b in spans)


def jitter(vals: list[float]) -> float:
    """Typical change from one reply to the next (median), so a single slow reply doesn't count as a jumpy line."""
    return statistics.median(abs(a - b) for a, b in zip(vals, vals[1:])) if len(vals) > 1 else 0.0


def crc_added(store, since: float, until: float | None = None) -> int | None:
    """Downstream CRC errors added since `since`, summing increases so a counter reset (router restart) doesn't distort it."""
    v = [r["crc_down"] for r in store.q("SELECT crc_down FROM dsl WHERE ts > ? AND ts <= ? ORDER BY ts",
                                        (since, until or time.time())) if r["crc_down"] is not None]
    return int(sum(b - a if b >= a else b for a, b in zip(v, v[1:]))) if v else None


def _dur(s: float) -> str:
    s = int(s)
    if s < 120:
        return f"{s} s"
    if s < 7200:
        return f"{s // 60} min"
    return f"{s // 3600} h {s % 3600 // 60} min"


def _compare(before: dict, after: dict) -> str:
    parts = []
    if before.get("down_kbps") and after.get("down_kbps"):
        parts.append(f"line speed {before['down_kbps'] / 1000:.1f} → {after['down_kbps'] / 1000:.1f} Mbps")
    if before.get("snr_down") is not None and after.get("snr_down") is not None:
        parts.append(f"noise margin {before['snr_down']:.1f} → {after['snr_down']:.1f} dB")
    if before.get("line_loss") is not None and after.get("line_loss") is not None:
        parts.append(f"line loss {before['line_loss']:.0f}% → {after['line_loss']:.0f}%")
    fixed = [s for s, v in after.get("sites", {}).items() if v >= 50 and before.get("sites", {}).get(s, 100) < 50]
    broke = [s for s, v in after.get("sites", {}).items() if v < 50 and before.get("sites", {}).get(s, 0) >= 50]
    still = [s for s, v in after.get("sites", {}).items() if v < 50 and s not in broke]
    if fixed:
        parts.append("now reachable: " + ", ".join(fixed))
    if broke:
        parts.append("stopped working: " + ", ".join(broke))
    if still:
        parts.append("still unreachable: " + ", ".join(still))
    return "; ".join(parts) or "no measurable change"


def current_ssid() -> str | None:
    """SSID of the connected Wi-Fi, or None."""
    try:
        out = subprocess.run(["netsh", "wlan", "show", "interfaces"], capture_output=True, text=True, timeout=5,
                             creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)).stdout
    except Exception:
        return None
    if not re.search(r"^\s*State\s*:\s*connected", out, re.M):
        return None
    m = re.search(r"^\s*SSID\s*:\s*(.+)$", out, re.M)
    return m.group(1).strip() if m else None


def load_env() -> dict:
    env = {}
    p = ENV_FILE
    if p.exists():
        for line in p.read_text(encoding="utf-8").splitlines():
            if "=" in line and not line.lstrip().startswith("#"):
                k, v = line.split("=", 1)
                env[k.strip()] = v.strip()
    return env


def save_env(updates: dict) -> None:
    """Change keys in .env, keeping every other line (and comments) as they are."""
    p = ENV_FILE
    lines = p.read_text(encoding="utf-8").splitlines() if p.exists() else []
    left = dict(updates)
    out = []
    for line in lines:
        k = line.split("=", 1)[0].strip() if "=" in line and not line.lstrip().startswith("#") else None
        if k in left:
            out.append(f"{k}={left.pop(k)}")
        else:
            out.append(line)
    out += [f"{k}={v}" for k, v in left.items()]
    tmp = p.with_suffix(".tmp")
    tmp.write_text("\n".join(out) + "\n", encoding="utf-8")
    tmp.replace(p)


def router_config(env: dict | None = None) -> dict:
    env = load_env() if env is None else env
    return {"url": env.get("ROUTER_URL", "https://192.168.1.1"), "user": env.get("ROUTER_USER", "admin"),
            "password": env.get("ROUTER_PASSWORD", ""), "type": env.get("ROUTER_TYPE", "zte")}


def _wifi_nic() -> str | None:
    stats = psutil.net_if_stats()
    for name in psutil.net_io_counters(pernic=True):
        if name.lower().startswith("wi-fi") and stats.get(name) and stats[name].isup:
            return name
    return None


class Collector:
    def __init__(self, store: Store):
        self.store = store
        cfg = router_config()
        self.router = make_router(cfg["type"], cfg["url"], cfg["user"], cfg["password"])
        self.vendors = netprobe.Vendors(DATA / "manuf.txt")
        self.stop_evt = threading.Event()
        self.paused = store.get("paused", "0") == "1"
        self.prev_counters: dict[str, tuple[int, int, float]] = {}
        self.prev_nic: tuple[int, int, float] | None = None
        self.missing_since: dict[str, float] = {}
        self.blocked: set[str] = set()
        self.status = {"router": "starting", "router_error": "", "internet": None, "last_poll": 0,
                       "home": True, "ssid": None}
        self.home_ssids = set(json.loads(store.get("home_ssids", "[]")))
        self.isp_edge = store.get("isp_edge") or None
        self.sites_now: dict[str, float | None] = {}
        saved = json.loads(store.get("site_down", "{}") or "{}")
        self.site_down_since: dict[str, float] = saved.get("since", {})
        self.site_ips: dict[str, str] = {}
        self.dns_at = 0.0
        self.site_down_told: dict[str, bool] = saved.get("told", {})
        self.reboot = {"state": "idle"}
        if not store.get("quality_v2_since"):  # from here on: inet1 = best website, inet2 = provider edge
            store.set("quality_v2_since", str(time.time()))
        self.live = {"series": {}, "ts": 0}
        self.raw = {"line": {}, "wan": {}, "ts": 0}  # latest router readings, as sent (Readings tab)
        self.devinfo: dict = {}
        self.ssdp: dict[str, dict] = {}
        self.inet_down_since: float | None = None
        self.my_mac = self._my_mac()
        self.threads: list[threading.Thread] = []

    @property
    def gw(self) -> str:
        """The router's address on the home network."""
        return self.router.host or "192.168.1.1"

    def set_router(self, kind: str, url: str, user: str, password: str):
        """Switch to another router (or login) without restarting the app."""
        self.router = make_router(kind, url, user, password)
        self.prev_counters.clear()
        self.blocked = set()
        self.devinfo = {}
        self.raw = {"line": {}, "wan": {}, "ts": 0}
        self.isp_edge = None
        self.status.update(router="starting", router_error="")
        self.store.event("app", f"Router settings changed: {url} ({'ZTE H188A' if kind == 'zte' else 'basic mode'})")

    def _my_mac(self) -> str:
        nic = _wifi_nic()
        for a in psutil.net_if_addrs().get(nic or "", []):
            if a.family == psutil.AF_LINK:
                return a.address.replace("-", ":").lower()
        return ""

    # ---------- lifecycle ----------
    def start(self):
        jobs = [(self.check_home, 20), (self.poll_fast, FAST), (self.poll_quality, QUALITY), (self.poll_sites, SITES_EVERY),
                (self.poll_slow, SLOW),
                (self.poll_discovery, DISCOVERY), (self.maintenance, 3600), (self.scheduled_speedtest, 300)]
        for fn, every in jobs:
            t = threading.Thread(target=self._loop, args=(fn, every), daemon=True, name=fn.__name__)
            t.start()
            self.threads.append(t)

    def stop(self):
        self.stop_evt.set()

    def set_paused(self, paused: bool):
        self.paused = paused
        self.store.set("paused", "1" if paused else "0")
        self.prev_counters.clear()
        self.prev_nic = None
        self.store.event("app", "Recording paused" if paused else "Recording resumed")

    def _loop(self, fn, every):
        while not self.stop_evt.is_set():
            t0 = time.time()
            away = not self.status["home"] and fn not in (self.check_home, self.maintenance)
            busy = self.reboot["state"] in ("sent", "waiting") and fn not in (self.maintenance,)
            if (not self.paused or fn in (self.maintenance, self.check_home)) and not away and not busy:
                try:
                    fn()
                except Unsupported:
                    pass  # this router type doesn't offer it; basic mode works without
                except LoginError as e:
                    self.status.update(router="login_failed", router_error=str(e))
                except (RouterError, OSError, ValueError) as e:
                    self.status.update(router="error", router_error=str(e)[:200])
                    log.warning("%s: %s", fn.__name__, e)
                except Exception:
                    log.exception("%s failed", fn.__name__)
            self.stop_evt.wait(max(1, every - (time.time() - t0)))

    # ---------- are we on the home network? ----------
    def check_home(self):
        ssid = current_ssid()
        if ssid and not self.home_ssids:
            return  # first run: home SSIDs are learnt from the router below
        home = ssid is None and self._router_answers() or (ssid in self.home_ssids)
        if home != self.status["home"]:
            self.store.event("network", "Back on the home network" if home else
                             f"Left the home network (now on {ssid or 'no Wi-Fi'}); home recording paused")
            self.prev_counters.clear()
            self.prev_nic = None
        self.status.update(home=home, ssid=ssid)

    def _router_answers(self) -> bool:
        return netprobe.ping(self.gw, 500) is not None

    def _learn_home(self, ssids):
        names = {s["ssid"] for s in ssids if s["enabled"] and s["ssid"]}
        if names and names != self.home_ssids:
            self.home_ssids = names
            self.store.set("home_ssids", json.dumps(sorted(names)))

    # ---------- websites ----------
    def poll_sites(self):
        now = time.time()
        # resolve names separately (cached 10 min) so the timing is the connection only.
        # Names that failed to resolve (e.g. right after wake, before Wi-Fi is up) are retried every round,
        # otherwise those sites would be recorded as down for 10 minutes without ever being tried.
        full = now - self.dns_at > 600
        todo = [st for st in SITES if full or st[0] not in self.site_ips]
        if todo:
            def res_ip(h):
                try:
                    return socket.gethostbyname(h)
                except OSError:
                    return None
            with ThreadPoolExecutor(len(todo)) as ex:
                ips = list(ex.map(lambda st: res_ip(st[1]), todo))
            self.site_ips.update({name: ip for (name, _), ip in zip(todo, ips) if ip})  # keep the old address if a refresh fails
            if full:
                self.dns_at = now
        with ThreadPoolExecutor(len(SITES)) as ex:
            res = list(ex.map(lambda st: netprobe.tcp_ping(self.site_ips[st[0]], 443, 2.0)
                              if st[0] in self.site_ips else None, SITES))
        self.sites_now = {name: ms for (name, _), ms in zip(SITES, res)}
        for name, ms in self.sites_now.items():
            since = self.site_down_since.get(name)
            if ms is None and since is None:
                self.site_down_since[name] = now
            elif ms is None and since and not self.site_down_told.get(name) and now - since >= 120 and any(self.sites_now.values()):
                self.store.event("site", f"{name} stopped answering (other websites still work)")
                self.site_down_told[name] = True
            elif ms is not None and since is not None:
                if self.site_down_told.pop(name, False):
                    self.store.event("site", f"{name} is reachable again after {_dur(now - since)}")
                self.site_down_since.pop(name, None)
        self.store.set("site_down", json.dumps({"since": self.site_down_since, "told": self.site_down_told}))
        self.store.many("INSERT INTO sites VALUES(?,?,?)", [(now, name, ms) for (name, _), ms in zip(SITES, res)])

    # ---------- fast: traffic + presence ----------
    def poll_fast(self):
        now = time.time()
        rows = []
        w = self.router.wifi_clients()
        self.status.update(router="ok" if self.router.kind != "basic" else "basic", router_error="", last_poll=now)
        self._learn_home(w["ssids"])
        if self.router.kind == "basic" and not self.home_ssids and self.status.get("ssid"):
            # no router list of Wi-Fi names: the network this laptop is on while the router answers is home
            self._learn_home([{"enabled": True, "ssid": self.status["ssid"]}])
        live = {}
        for s in w["ssids"]:
            if not s["enabled"]:
                continue
            key = s["band"] or s["alias"]
            d = self._delta(key, s["tx_bytes"], s["rx_bytes"], now)  # AP sends = clients download
            if d:
                rows.append((now, key, d[0], d[1], d[2]))
                live[key] = {"down_bps": d[0] * 8 / d[2], "up_bps": d[1] * 8 / d[2], "ssid": s["ssid"],
                             "channel": s["channel"]}
        nic = _wifi_nic()
        if nic:
            c = psutil.net_io_counters(pernic=True)[nic]
            if self.prev_nic:
                dr, ds, dt = c.bytes_recv - self.prev_nic[0], c.bytes_sent - self.prev_nic[1], now - self.prev_nic[2]
                if dr >= 0 and ds >= 0 and 0 < dt < 120:
                    rows.append((now, "laptop", dr, ds, dt))
                    live["laptop"] = {"down_bps": dr * 8 / dt, "up_bps": ds * 8 / dt}
            self.prev_nic = (c.bytes_recv, c.bytes_sent, now)
        if rows:
            self.store.many("INSERT INTO traffic VALUES(?,?,?,?,?)", rows)
        self.live = {"series": live, "ts": now}
        self._presence(w["clients"], now)
        if self.store.get("baseline_done") != "1":
            self.store.set("baseline_done", "1")

    def _delta(self, key, tx, rx, now):
        prev = self.prev_counters.get(key)
        self.prev_counters[key] = (tx, rx, now)
        if not prev:
            return None
        dt = now - prev[2]
        dd, du = tx - prev[0], rx - prev[1]
        if dt <= 0 or dt > 120:
            return None
        # counters are 32-bit on some firmwares: unwrap, and drop resets (router reboot)
        if dd < 0:
            dd = dd + 2**32 if prev[0] > 3_000_000_000 else None
        if du < 0:
            du = du + 2**32 if prev[1] > 3_000_000_000 else None
        if dd is None or du is None:
            return None
        return dd, du, dt

    def _presence(self, clients, now):
        seen = set()
        for c in clients:
            mac = c.get("MACAddress", "").lower()
            if not mac:
                continue
            seen.add(mac)
            self.missing_since.pop(mac, None)
            band = {"SSID1": "2.4GHz", "SSID2": "2.4GHz", "SSID5": "5GHz", "SSID6": "5GHz"}.get(c.get("AliasName"), c.get("AliasName"))
            row = self.store.one("SELECT * FROM devices WHERE mac=?", (mac,))
            name = c.get("HostName") or ""
            if row is None:
                vendor = self.vendors.lookup(mac)
                self.store.x("""INSERT INTO devices(mac, hostname, vendor, private, kind, ip, ipv6, band, first_seen,
                                last_seen, online) VALUES(?,?,?,?,?,?,?,?,?,?,1)""",
                             (mac, name, vendor, int(netprobe.is_private_mac(mac)),
                              netprobe.guess_type(name, vendor, None), c.get("IPAddress"), c.get("IPV6Address"),
                              band, now, now))
                baseline = self.store.get("baseline_done") == "1"
                self.store.event("new_device" if baseline else "found",
                                 f"{'New device joined' if baseline else 'Found on first scan'}: {name or mac}", mac)
                self.store.x("INSERT INTO sessions(mac,start) VALUES(?,?)", (mac, now))
                if baseline and self.store.get("notify_new_devices", "1") == "1":
                    self.notify("New device on your network", f"{name or 'Unknown device'} ({c.get('IPAddress', '')})")
            else:
                if not row["online"]:
                    self.store.x("INSERT INTO sessions(mac,start) VALUES(?,?)", (mac, now))
                    self.store.event("joined", f"{row['alias'] or name or mac} connected", mac)
                self.store.x("UPDATE devices SET hostname=COALESCE(NULLIF(?,''),hostname), ip=?, ipv6=?, band=?, "
                             "last_seen=?, online=1 WHERE mac=?",
                             (name, c.get("IPAddress"), c.get("IPV6Address"), band, now, mac))
        for row in self.store.q("SELECT mac, alias, hostname FROM devices WHERE online=1"):
            mac = row["mac"]
            if mac in seen:
                continue
            first_missing = self.missing_since.setdefault(mac, now)
            grace = 300 if now - self.reboot.get("online_at", 0) < 300 else OFFLINE_AFTER
            if now - first_missing >= grace:
                self.store.x("UPDATE devices SET online=0 WHERE mac=?", (mac,))
                self.store.x("UPDATE sessions SET end=? WHERE mac=? AND end IS NULL", (first_missing, mac))
                self.store.event("left", f"{row['alias'] or row['hostname'] or mac} disconnected", mac)
                self.missing_since.pop(mac, None)

    # ---------- quality ----------
    def poll_quality(self):
        now = time.time()
        gw = netprobe.ping(self.gw)
        # your line + the provider's access network: ping the provider's edge router
        if not self.isp_edge or (int(now) % 3600 < QUALITY and netprobe.ping(self.isp_edge, 800) is None):
            edge = netprobe.find_isp_edge()
            if edge:
                self.isp_edge = edge
                self.store.set("isp_edge", edge)
        line = netprobe.ping(self.isp_edge, 1000) if self.isp_edge else None
        # beyond the provider: best answer among the websites checked in the last round
        answered = [v for v in self.sites_now.values() if v is not None]
        best = min(answered) if answered else None
        dns = netprobe.dns_time("www.facebook.com")
        self.store.x("INSERT INTO quality VALUES(?,?,?,?,?)", (now, gw, best, line, dns))
        online = bool(answered) if self.sites_now else None
        if online is False and self.inet_down_since is None:
            self.inet_down_since = now
        elif online and self.inet_down_since is not None:
            gone = now - self.inet_down_since
            if gone >= 20:
                self.store.event("internet", f"No website could be reached for {_dur(gone)}")
            self.inet_down_since = None
        self.status["internet"] = online
        # MAC table: AgingTm counts down from 300 s since the device last sent a frame
        try:
            for m in self.router.mac_table():
                mac = m["MACAddr"].lower()
                idle = max(0.0, 300 - float(m.get("AgingTm") or 0))
                self.store.x("UPDATE devices SET last_active=? WHERE mac=?", (now - idle, mac))
        except RouterError:
            pass

    # ---------- slow: line + leases + blocks ----------
    def poll_slow(self):
        now = time.time()
        d = self.router.dsl()
        prev = self.store.one("SELECT wan_uptime, down_kbps, down_max FROM dsl ORDER BY ts DESC LIMIT 1")
        ln0 = d["line"]
        if (prev and d["wan_connected"] and prev["wan_uptime"] and d["wan_uptime"] < prev["wan_uptime"]
                and self.reboot["state"] not in ("sent", "waiting", "settling")):
            try:
                now_k, now_max = float(ln0.get("Downstream_current_rate")), float(ln0.get("Downstream_max_rate"))
                speed = (f" Line speed {prev['down_kbps'] / 1000:.1f} → {now_k / 1000:.1f} Mbps, "
                         f"line could carry {prev['down_max'] / 1000:.1f} → {now_max / 1000:.1f} Mbps.")
            except (TypeError, ValueError):
                speed = ""
            self.store.event("router", "The connection to WE restarted (router reboot or WE reconnected the line)." + speed)
            self.isp_edge = None
        ln = d["line"]
        # keep the raw readings for the Readings tab; the PPPoE login name stays out
        self.raw = {"line": dict(ln), "wan": {k: v for k, v in d.get("wan", {}).items() if k not in ("UserName", "AuthType")},
                    "ts": now}
        if not self.devinfo:
            try:
                self.devinfo = {k: v for k, v in self.router.device_info().items() if k != "SerialNumber"}
            except RouterError:
                pass

        def num(k, scale=1.0):
            try:
                return float(ln.get(k)) * scale
            except (TypeError, ValueError):
                return None
        self.store.x("INSERT INTO dsl VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", (
            now, num("Downstream_current_rate"), num("Upstream_current_rate"), num("Downstream_max_rate"),
            num("Upstream_max_rate"), num("Downstream_noise_margin", .1), num("Upstream_noise_margin", .1),
            num("Downstream_attenuation", .1), num("Upstream_attenuation", .1), num("DownCrc_errors"),
            num("UpCrc_errors"), num("Fec_errors"), num("Link_retrain"), int(d["wan_connected"]), d["wan_uptime"]))
        for l in self.router.dhcp_leases():
            mac = l.get("MACAddr", "").lower()
            try:
                exp = now + float(l.get("ExpiredTime") or 0)
            except ValueError:
                continue
            self.store.x("UPDATE devices SET lease_expires=?, hostname=COALESCE(NULLIF(hostname,''),?) WHERE mac=?",
                         (exp, l.get("HostName") or "", mac))
        self.blocked = self.router.blocked_macs()

    # ---------- discovery ----------
    def poll_discovery(self):
        if self.vendors.ensure():
            for r in self.store.q("SELECT mac FROM devices WHERE vendor IS NULL OR vendor=''"):
                v = self.vendors.lookup(r["mac"])
                if v:
                    self.store.x("UPDATE devices SET vendor=? WHERE mac=?", (v, r["mac"]))
        self.ssdp = netprobe.ssdp_scan()
        for r in self.store.q("SELECT * FROM devices WHERE online=1"):
            info = self.ssdp.get(r["ip"] or "")
            rtt = netprobe.ping(r["ip"], 800) if r["ip"] else None
            kind = netprobe.guess_type(r["hostname"], r["vendor"], info)
            self.store.x("UPDATE devices SET ssdp=COALESCE(?, ssdp), ping_ms=?, kind=CASE WHEN ?='unknown' "
                         "THEN kind ELSE ? END WHERE mac=?",
                         (json.dumps(info) if info else None, rtt, kind, kind, r["mac"]))

    def maintenance(self):
        self.store.rollup()

    def scheduled_speedtest(self):
        hours = float(self.store.get("speedtest_every_h", "0") or 0)
        if hours <= 0:
            return
        last = self.store.one("SELECT MAX(ts) t FROM speedtests")["t"] or 0
        if time.time() - last >= hours * 3600:
            self.run_speedtest()

    def run_speedtest(self) -> dict:
        r = speedtest.run()
        if r.get("error") == "a test is already running":
            return r
        self.store.x("INSERT INTO speedtests VALUES(?,?,?,?,?,?)",
                     (time.time(), r["down_mbps"], r["up_mbps"], r["ping_ms"], r["jitter_ms"], r["error"]))
        return r

    # ---------- router restart ----------
    def _snapshot(self) -> dict:
        line = self.store.one("SELECT * FROM dsl ORDER BY ts DESC LIMIT 1") or {}
        since = time.time() - 600
        rows = self.store.q("SELECT site, AVG(CASE WHEN ms IS NULL THEN 0 ELSE 1 END) ok FROM sites WHERE ts > ? GROUP BY site",
                            (since,))
        q = self.store.q("SELECT inet2 FROM quality WHERE ts > ?", (since,))
        loss = 100 * sum(r["inet2"] is None for r in q) / len(q) if q else None
        return {"down_kbps": line.get("down_kbps"), "up_kbps": line.get("up_kbps"), "snr_down": line.get("snr_down"),
                "sites": {r["site"]: round(r["ok"] * 100) for r in rows}, "line_loss": loss}

    def restart_router(self):
        """Reboot the router, wait for it and the internet to come back, then compare before/after."""
        if "reboot" not in self.router.caps:
            self.router.reboot()  # raises Unsupported with the reason
        if self.reboot["state"] in ("sent", "waiting", "settling"):
            raise RouterError("a restart is already in progress")
        before = self._snapshot()
        t0 = time.time()
        self.reboot = {"state": "sent", "started": t0, "before": before}
        self.store.event("router", f"Router restart requested from {APP_NAME}")
        self.router.reboot()
        threading.Thread(target=self._watch_restart, args=(t0, before), daemon=True).start()

    def _watch_restart(self, t0, before):
        self.reboot["state"] = "waiting"
        time.sleep(20)  # let it go down first
        back = online = None
        while time.time() - t0 < 600 and not self.stop_evt.is_set():
            if back is None and netprobe.ping(self.gw, 800) is not None:
                back = time.time()
                self.reboot["router_back"] = back - t0
            if back and any(netprobe.tcp_ping(h, 443, 2) is not None for _, h in SITES[:5]):
                online = time.time()
                self.reboot["online"] = online - t0
                break
            time.sleep(5)
        if not online:
            self.reboot["state"] = "failed"
            self.store.event("router", "Router restarted but the internet didn't come back within 10 minutes")
            return
        self.reboot["state"] = "settling"
        self.reboot["online_at"] = online
        self.isp_edge = None          # the new session may leave WE by another router
        self.inet_down_since = None   # the restart's own downtime is not an outage
        self.sites_now = {}
        self.missing_since.clear()
        self.prev_counters.clear()
        self.store.event("router", f"Router back online {int(online - t0)} s after the restart; comparing for 5 minutes")
        time.sleep(300)
        after = self._snapshot()
        self.reboot.update(state="done", after=after, finished=time.time())
        self.store.event("router", "Restart result: " + _compare(before, after))

    # ---------- blocking ----------
    def block(self, mac: str):
        mac = mac.lower()
        if mac == self.my_mac:
            raise RouterError("refusing to block this laptop (it would cut off the monitor itself)")
        row = self.store.one("SELECT alias, hostname FROM devices WHERE mac=?", (mac,)) or {}
        self.router.block(mac, row.get("alias") or row.get("hostname") or "device")
        self.blocked = self.router.blocked_macs()
        self.store.event("blocked", f"Blocked internet for {row.get('alias') or row.get('hostname') or mac}", mac)

    def unblock(self, mac: str):
        mac = mac.lower()
        self.router.unblock(mac)
        self.blocked = self.router.blocked_macs()
        row = self.store.one("SELECT alias, hostname FROM devices WHERE mac=?", (mac,)) or {}
        self.store.event("unblocked", f"Unblocked {row.get('alias') or row.get('hostname') or mac}", mac)

    # hook set by the desktop shell for Windows notifications
    def notify(self, title: str, msg: str):
        pass
