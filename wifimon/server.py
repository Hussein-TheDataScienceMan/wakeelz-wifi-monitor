"""Local HTTP API + static dashboard. Bound to 127.0.0.1 only."""
from __future__ import annotations

import json
import os
import statistics
import threading
import time
from datetime import datetime, timedelta

import psutil
from flask import Flask, jsonify, request, send_from_directory

from . import __version__, speedtest
from .collector import Collector, crc_added, jitter, router_config, save_env, settling
from .router import KINDS, RouterError, ZteRouter, detect, host_of, is_home_address, normalise_url

from .paths import WEB  # noqa: E402
RANGES = {"10m": 600, "1h": 3600, "6h": 6 * 3600, "24h": 86400, "7d": 7 * 86400, "30d": 30 * 86400}


def day_start(ts: float | None = None) -> float:
    d = datetime.fromtimestamp(ts or time.time())
    return datetime(d.year, d.month, d.day).timestamp()


# ---------------- plain-language grading ----------------
def grade_connection(lat, jitter, loss, online):
    if not online:
        return {"grade": "offline", "label": "No internet", "say": "Your devices can reach the router, but the router can't reach the internet."}
    if lat is None:
        return {"grade": "unknown", "label": "Checking…", "say": "Collecting the first measurements."}
    if loss < 1 and lat < 40 and jitter < 10:
        return {"grade": "excellent", "label": "Excellent", "say": "Fast and steady. Good for gaming, calls and 4K."}
    if loss < 3 and lat < 80 and jitter < 25:
        return {"grade": "good", "label": "Good", "say": "Steady connection. Calls and streaming should be smooth."}
    if loss < 8 and lat < 150:
        return {"grade": "fair", "label": "Fair", "say": "Some lag or dropped packets. Video calls may stutter."}
    return {"grade": "poor", "label": "Poor", "say": "Slow or unstable right now. Pages may hang and calls will break up."}


def grade_line(snr, att):
    if snr is None:
        return {"grade": "unknown", "label": "Unknown", "say": ""}
    if snr >= 10 and (att or 0) < 30:
        return {"grade": "excellent", "label": "Healthy", "say": "Your phone line signal is clean with plenty of headroom."}
    if snr >= 6:
        return {"grade": "good", "label": "OK", "say": "The line is fine, with a modest safety margin against noise."}
    return {"grade": "poor", "label": "Weak", "say": "Little margin against noise: the line may drop or slow down. Worth a call to your provider."}


def suitability(lat, jitter, loss, down_mbps):
    def ok(cond):
        return None if cond is None else bool(cond)
    return [
        {"what": "Browsing & messaging", "ok": ok(lat is not None and loss < 10)},
        {"what": "Video calls", "ok": ok(lat is not None and lat < 150 and jitter < 30 and loss < 3)},
        {"what": "Online gaming", "ok": ok(lat is not None and lat < 60 and jitter < 15 and loss < 1)},
        {"what": "HD streaming", "ok": None if down_mbps is None else down_mbps >= 5},
        {"what": "4K streaming", "ok": None if down_mbps is None else down_mbps >= 25},
    ]


def quality_window(store, seconds=300, now: float | None = None):
    """Three separate measurements, so the verdict can say WHERE the problem is:
    router_ms = laptop→router (Wi-Fi); line_* = home→provider edge (the phone line);
    latency = best website connect time; sites = per-website reachability."""
    now = now or time.time()
    v2 = float(store.get("quality_v2_since", "0") or 0)
    since = max(now - seconds, v2)
    rows = store.q("SELECT ts, gw, inet1, inet2, dns FROM quality WHERE ts > ? AND ts <= ? ORDER BY ts", (since - 120, now))
    # after a gap (laptop asleep/off, app paused) the network takes ~a minute to come back:
    # those first samples are the laptop waking up, not the connection, so leave them out
    settle = 0.0
    if rows:
        prev = store.one("SELECT MAX(ts) t FROM quality WHERE ts < ?", (rows[0]["ts"],))["t"]
        spans = settling([prev or 0] + [r["ts"] for r in rows])
        settle = spans[-1][1] if spans else 0.0
    rows = [r for r in rows if r["ts"] > max(since, settle)]
    if not rows:
        return None
    since = rows[0]["ts"]
    web = [r["inet1"] for r in rows if r["inet1"] is not None]
    line = [r["inet2"] for r in rows]
    line_ok = [v for v in line if v is not None]
    gws = [r["gw"] for r in rows if r["gw"] is not None]
    dns = [r["dns"] for r in rows if r["dns"] is not None]
    jit = jitter(line_ok)
    from .collector import SITES
    names = [n for n, _ in SITES]
    sites = store.q(f"""SELECT site, COUNT(*) n, SUM(ms IS NOT NULL) ok, AVG(ms) ms FROM sites WHERE ts > ? AND ts <= ?
                        AND site IN ({",".join("?" * len(names))}) GROUP BY site""",
                     (max(now - max(seconds, 600), settle), now, *names))
    sites = [{"site": r["site"], "ok_pct": round(100 * r["ok"] / r["n"]), "ms": r["ms"]} for r in sites]
    # how full the line was: everything the Wi-Fi bands carried, averaged over the window
    t = store.one("SELECT SUM(down) d, SUM(secs) s FROM traffic WHERE ts > ? AND ts <= ? AND series IN ('2.4GHz','5GHz')",
                  (since, now))
    span = max(1.0, now - since)
    busy_mbps = round((t["d"] or 0) * 8 / span / 1e6, 1) if t else None
    return {"latency": statistics.median(web) if web else None,
            "line_ms": statistics.median(line_ok) if line_ok else None,
            "line_loss": round(100 * (len(line) - len(line_ok)) / len(line), 1),
            "jitter": round(jit, 1), "loss": round(100 * (len(line) - len(line_ok)) / len(line), 1),
            "router_ms": statistics.median(gws) if gws else None,
            "router_loss": round(100 * (len(rows) - len(gws)) / len(rows), 1),
            "dns_ms": statistics.median(dns) if dns else None, "samples": len(rows), "sites": sites,
            "busy_mbps": busy_mbps, "crc_added": crc_added(store, since - 60, now)}


def assess(q: dict | None, online: bool | None, home: bool, ssid: str | None, sync_mbps: float | None = None) -> dict:
    """Plain-language verdict that names where the fault is."""
    if not home:
        return {"grade": "away", "label": "Away", "where": "away",
                "say": f"You're on {ssid or 'another network'}, not your home Wi-Fi. Home recording resumes when you're back."}
    if not q:
        return {"grade": "unknown", "label": "Checking…", "where": None, "say": "Collecting the first measurements."}
    sites = q.get("sites") or []
    dead = [s["site"] for s in sites if s["ok_pct"] < 20]
    fine = [s["site"] for s in sites if s["ok_pct"] >= 80]
    if (q.get("router_loss") or 0) > 30:
        return {"grade": "poor", "label": "Wi-Fi problem", "where": "wifi",
                "say": "This laptop is struggling to reach the router itself. Move closer or check the router."}
    if online is False:
        return {"grade": "offline", "label": "No internet", "where": "provider",
                "say": "The router is fine, but no website answers. The connection beyond your home is down."}
    if q.get("samples", 0) >= 6 and ((q.get("line_loss") or 0) > 5 or (q.get("jitter") or 0) > 30):
        busy = q.get("busy_mbps")
        if busy and sync_mbps and busy >= 0.7 * sync_mbps:
            # a full line queues and drops pings: that's usage, not a fault
            return {"grade": "fair", "label": "line full", "where": "busy",
                    "say": f"The line is full: your devices are pulling {busy:.0f} of the {sync_mbps:.0f} Mbps it can carry, "
                           "so other things feel slow and lag. That's heavy use, not a fault. It clears once the download finishes."}
        extra = f" {', '.join(dead)} also can't be reached." if dead else ""
        return {"grade": "poor", "label": "unstable", "where": "line",
                "say": (f"Your line to WE is dropping {q['line_loss']:.0f}% of messages." if (q.get("line_loss") or 0) > 5
                        else f"Your line to WE is jumpy: replies swing by about {q['jitter']:.0f} ms from one to the next.")
                       + f" That's the phone line or WE's local equipment.{extra}"}
    if dead and fine:
        return {"grade": "partial", "label": "partly working", "where": "provider-route",
                "say": f"Most websites work, but {_list(dead)} can't be reached. The fault is inside WE's network, not your home or line."}
    lat = q.get("latency")
    if lat is None:
        return {"grade": "unknown", "label": "Checking…", "where": None, "say": "Collecting the first measurements."}
    if lat < 60 and (q.get("jitter") or 0) < 10:
        return {"grade": "excellent", "label": "excellent", "where": None, "say": "Fast and steady. Good for gaming, calls and 4K."}
    if lat < 120:
        return {"grade": "good", "label": "good", "where": None, "say": "Steady connection. Calls and streaming should be smooth."}
    return {"grade": "fair", "label": "slow", "where": "provider", "say": "Websites answer slowly. Pages and calls may lag."}


def grade_minute(store, m: int) -> tuple[str, str | None]:
    """The verdict the sign line would have shown at the end of minute m, rebuilt from recorded data."""
    if not store.one("SELECT 1 x FROM quality WHERE ts >= ? AND ts < ? LIMIT 1", (m, m + 60)):
        return "none", None  # laptop asleep/off, app paused or away from home
    q = quality_window(store, 300, now=m + 60)
    if not q:
        return "none", None  # only the settling minute after a gap
    online = any(s["ok_pct"] > 0 for s in q["sites"]) if q["sites"] else None
    line = store.one("SELECT down_kbps FROM dsl WHERE ts <= ? ORDER BY ts DESC LIMIT 1", (m + 60,)) or {}
    a = assess(q, online, True, None, (line.get("down_kbps") or 0) / 1000 or None)
    return a["grade"], a.get("where")


_grade_lock = threading.Lock()


def grade_history(store, since: float, until: float) -> list[dict]:
    """Per-minute verdicts between since and until; minutes not graded yet are worked out once and kept."""
    v2 = float(store.get("quality_v2_since", "0") or 0)
    first = int(max(since, v2) // 60 * 60)
    last = int(until // 60 * 60) - 60  # the current minute isn't finished
    with _grade_lock:
        have = {r["ts"] for r in store.q("SELECT ts FROM grades WHERE ts >= ? AND ts <= ?", (first, last))}
        todo = [m for m in range(first, last + 1, 60) if m not in have]
        if todo:
            store.many("INSERT OR REPLACE INTO grades VALUES(?,?,?)", [(m, *grade_minute(store, m)) for m in todo])
    return store.q("SELECT ts, grade, where_ FROM grades WHERE ts >= ? AND ts <= ? ORDER BY ts", (first, last))


def _restart_result(r):
    from .collector import _compare
    return _compare(r.get("before", {}), r.get("after", {}))


def _list(names):
    return names[0] if len(names) == 1 else ", ".join(names[:-1]) + " and " + names[-1]


def create_app(col: Collector) -> Flask:
    store = col.store
    app = Flask(__name__, static_folder=None)

    @app.before_request
    def only_this_app():
        # Changes may only come from the app's own page (or a local script with no Origin): a web page open in a
        # browser must not be able to restart the router or change its login through this local server.
        if request.host.split(":")[0] not in ("127.0.0.1", "localhost"):
            return jsonify({"ok": False, "error": "Open the app at 127.0.0.1."}), 403  # blocks DNS-rebinding pages
        if request.method != "GET":
            origin = request.headers.get("Origin")
            if origin is not None and origin not in ("http://127.0.0.1:8765", "http://localhost:8765"):
                return jsonify({"ok": False, "error": "Not allowed from another site."}), 403
            if request.headers.get("Sec-Fetch-Site") in ("cross-site", "same-site"):
                return jsonify({"ok": False, "error": "Not allowed from another site."}), 403

    @app.after_request
    def no_cache(r):
        r.headers["Cache-Control"] = "no-store"
        return r

    @app.get("/")
    def index():
        return send_from_directory(WEB, "index.html")

    @app.get("/<path:p>")
    def static_files(p):
        return send_from_directory(WEB, p)

    # ---------- overview ----------
    @app.get("/api/summary")
    def summary():
        q = quality_window(store, 300) or {}
        line = store.one("SELECT * FROM dsl ORDER BY ts DESC LIMIT 1") or {}
        last_test = store.one("SELECT * FROM speedtests WHERE error IS NULL ORDER BY ts DESC LIMIT 1")
        online_inet = col.status.get("internet")
        conn = {**q, **assess(q, online_inet, col.status.get("home", True), col.status.get("ssid"),
                              (line.get("down_kbps") or 0) / 1000 or None)}
        down_est = last_test["down_mbps"] if last_test else (line.get("down_kbps") or 0) / 1000 * 0.9 or None
        devices = store.q("SELECT online, last_active FROM devices")
        now = time.time()
        return jsonify({
            "now": now,
            "paused": col.paused,
            "router": col.status,
            "live": col.live,
            "connection": conn,
            "router_kind": col.router.kind,
            "suitable": [{**x, "ok": False} for x in suitability(None, 0, 0, None)] if online_inet is False
                        else suitability(q.get("latency"), q.get("jitter", 0), q.get("loss", 0), down_est),
            "reboot": {k: v for k, v in col.reboot.items() if k != "before" and k != "after"} | (
                {"result": _restart_result(col.reboot)} if col.reboot.get("state") == "done" else {}),
            "line": {**line, **grade_line(line.get("snr_down"), line.get("att_down")),
                     "plan_mbps": float(store.get("plan_mbps", "30") or 0)},
            "speedtest": last_test,
            "speedtest_running": speedtest.is_running(),
            "devices": {"online": sum(d["online"] for d in devices),
                        "active": sum(1 for d in devices if d["online"] and d["last_active"] and now - d["last_active"] < 30),
                        "known": len(devices), "blocked": len(col.blocked)},
            "usage_today": usage_totals(day_start()),
        })

    def usage_totals(since: float) -> dict:
        rows = store.q("SELECT series, SUM(down) d, SUM(up) u FROM traffic WHERE ts >= ? GROUP BY series", (since,))
        hr = store.q("SELECT series, SUM(down) d, SUM(up) u FROM traffic_hour WHERE hour*3600 >= ? GROUP BY series", (since,))
        out: dict[str, dict] = {}
        for r in rows + hr:
            o = out.setdefault(r["series"], {"down": 0, "up": 0})
            o["down"] += r["d"] or 0
            o["up"] += r["u"] or 0
        wifi_d = sum(v["down"] for k, v in out.items() if k != "laptop")
        wifi_u = sum(v["up"] for k, v in out.items() if k != "laptop")
        lap = out.get("laptop", {"down": 0, "up": 0})
        return {"bands": out, "network": {"down": wifi_d, "up": wifi_u},
                "laptop": lap, "others": {"down": max(0, wifi_d - lap["down"]), "up": max(0, wifi_u - lap["up"])}}

    # ---------- traffic ----------
    @app.get("/api/traffic")
    def traffic():
        span = RANGES.get(request.args.get("range", "1h"), 3600)
        since = time.time() - span
        bucket = max(5, int(span / 240))
        rows = store.q(f"""SELECT CAST(ts/{bucket} AS INTEGER)*{bucket} b, series, SUM(down) d, SUM(up) u
                           FROM traffic WHERE ts >= ? GROUP BY b, series ORDER BY b""", (since,))
        if span > 7 * 86400:
            rows += store.q(f"""SELECT CAST(hour*3600/{bucket} AS INTEGER)*{bucket} b, series, SUM(down) d, SUM(up) u
                                FROM traffic_hour WHERE hour*3600 >= ? GROUP BY b, series""", (since,))
        series: dict[str, list] = {}
        for r in rows:
            series.setdefault(r["series"], []).append([r["b"], r["d"] * 8 / bucket / 1e6, r["u"] * 8 / bucket / 1e6])
        for v in series.values():
            v.sort()
        return jsonify({"bucket": bucket, "since": since, "series": series})

    @app.get("/api/usage")
    def usage():
        days = int(request.args.get("days", 30))
        out = []
        for i in range(days - 1, -1, -1):
            start = day_start(time.time() - i * 86400)
            end = start + 86400
            rows = store.q("SELECT series, SUM(down) d, SUM(up) u FROM traffic WHERE ts>=? AND ts<? GROUP BY series",
                           (start, end))
            rows += store.q("SELECT series, SUM(down) d, SUM(up) u FROM traffic_hour WHERE hour*3600>=? AND hour*3600<? "
                            "GROUP BY series", (start, end))
            day = {"day": start, "network": 0, "laptop": 0}
            for r in rows:
                tot = (r["d"] or 0) + (r["u"] or 0)
                day["laptop" if r["series"] == "laptop" else "network"] += tot
            day["others"] = max(0, day["network"] - day["laptop"])
            out.append(day)
        return jsonify({"days": out, "week": usage_totals(day_start(time.time() - 6 * 86400)),
                        "month": usage_totals(day_start(time.time() - 29 * 86400)), "today": usage_totals(day_start())})

    # ---------- devices ----------
    def online_seconds(mac: str, since: float) -> float:
        now = time.time()
        total = 0.0
        for s in store.q("SELECT start, end FROM sessions WHERE mac=? AND (end IS NULL OR end > ?)", (mac, since)):
            total += (s["end"] or now) - max(s["start"], since)
        return total

    def device_view(d: dict) -> dict:
        now = time.time()
        d = dict(d)
        d["ssdp"] = json.loads(d["ssdp"]) if d.get("ssdp") else None
        d["blocked"] = d["mac"] in col.blocked
        d["is_this_laptop"] = d["mac"] == col.my_mac
        d["name"] = d.get("alias") or (d["ssdp"] or {}).get("friendlyName") or d.get("hostname") or "Unknown device"
        idle = now - d["last_active"] if d.get("last_active") else None
        d["idle_s"] = idle
        d["active"] = bool(d["online"] and idle is not None and idle < 30)
        d["online_today_s"] = online_seconds(d["mac"], day_start())
        if d["is_this_laptop"]:
            d["live"] = col.live["series"].get("laptop")
        return d

    @app.get("/api/devices")
    def devices():
        rows = store.q("SELECT * FROM devices ORDER BY online DESC, last_seen DESC")
        return jsonify([device_view(r) for r in rows])

    @app.get("/api/devices/<mac>")
    def device(mac):
        r = store.one("SELECT * FROM devices WHERE mac=?", (mac.lower(),))
        if not r:
            return jsonify({"error": "not found"}), 404
        v = device_view(r)
        since = time.time() - 7 * 86400
        v["sessions"] = store.q("SELECT start, end FROM sessions WHERE mac=? AND (end IS NULL OR end > ?) ORDER BY start",
                                (r["mac"], since))
        v["events"] = store.q("SELECT * FROM events WHERE mac=? ORDER BY ts DESC LIMIT 50", (r["mac"],))
        v["week_online_s"] = online_seconds(r["mac"], since)
        return jsonify(v)

    @app.post("/api/devices/<mac>")
    def edit_device(mac):
        body = request.get_json(force=True) or {}
        for key in ("alias", "notes", "trusted", "kind"):
            if key in body:
                val = body[key]
                if key == "trusted":
                    val = 1 if val else 0
                store.x(f"UPDATE devices SET {key}=? WHERE mac=?", (val, mac.lower()))
        return jsonify({"ok": True})

    @app.post("/api/devices/<mac>/block")
    def block(mac):
        try:
            col.block(mac)
        except RouterError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify({"ok": True})

    @app.post("/api/devices/<mac>/unblock")
    def unblock(mac):
        try:
            col.unblock(mac)
        except RouterError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify({"ok": True})

    @app.delete("/api/devices/<mac>")
    def forget(mac):
        store.x("DELETE FROM devices WHERE mac=? AND online=0", (mac.lower(),))
        store.x("DELETE FROM sessions WHERE mac=?", (mac.lower(),))
        return jsonify({"ok": True})

    # ---------- quality ----------
    @app.get("/api/quality")
    def quality():
        span = RANGES.get(request.args.get("range", "1h"), 3600)
        since = time.time() - span
        bucket = max(10, int(span / 240))
        v2 = float(store.get("quality_v2_since", "0") or 0)
        rows = store.q(f"""SELECT CAST(ts/{bucket} AS INTEGER)*{bucket} b, AVG(gw) gw, AVG(inet1) web, AVG(inet2) line,
                             SUM(CASE WHEN inet2 IS NULL THEN 1 ELSE 0 END)*100.0/COUNT(*) loss,
                             SUM(CASE WHEN inet1 IS NULL THEN 1 ELSE 0 END)*100.0/COUNT(*) down, AVG(dns) dns
                           FROM quality WHERE ts >= ? GROUP BY b ORDER BY b""", (max(since, v2),))
        pts = [{"t": r["b"], "latency": r["web"], "line": r["line"], "router": r["gw"], "loss": r["loss"],
                "down": r["down"], "dns": r["dns"]} for r in rows]
        line = store.q(f"""SELECT CAST(ts/{max(60, bucket)} AS INTEGER)*{max(60, bucket)} b, AVG(down_kbps) down,
                             AVG(up_kbps) up, AVG(snr_down) snr_down, AVG(snr_up) snr_up, MAX(crc_down) crc_down,
                             MAX(retrains) retrains, MIN(wan_up) wan_up
                           FROM dsl WHERE ts >= ? GROUP BY b ORDER BY b""", (since,))
        tests = store.q("SELECT * FROM speedtests ORDER BY ts DESC LIMIT 20")
        win = quality_window(store, min(span, 3600))
        outages = store.q("SELECT * FROM events WHERE kind IN ('internet','site') AND ts >= ? ORDER BY ts DESC LIMIT 100",
                          (max(since, v2),))
        return jsonify({"points": pts, "line": line, "speedtests": tests, "window": win, "outages": outages,
                        "bucket": bucket})

    @app.get("/api/sites")
    def sites():
        span = RANGES.get(request.args.get("range", "1h"), 3600)
        since = time.time() - span
        bucket = max(60, int(span / 120))
        from .collector import SITES
        names = [n for n, _ in SITES]
        rows = store.q(f"""SELECT site, CAST(ts/{bucket} AS INTEGER)*{bucket} b, AVG(ms IS NOT NULL)*100 ok, AVG(ms) ms
                           FROM sites WHERE ts >= ? AND site IN ({",".join("?" * len(names))})
                           GROUP BY site, b ORDER BY b""", (since, *names))
        out: dict[str, list] = {}
        for r in rows:
            out.setdefault(r["site"], []).append([r["b"], round(r["ok"]), r["ms"]])
        return jsonify({"bucket": bucket, "since": since, "sites": out, "now": col.sites_now})

    # ---------- router setup ----------
    def _router_form(body: dict) -> tuple[dict | None, str | None]:
        """Validate the setup form. A blank password keeps the saved one, but only for the same router address."""
        cur = router_config()
        url = normalise_url(body.get("url") or "")
        host = host_of(url)
        if not is_home_address(host):
            return None, "Enter the router's address on your home network, like 192.168.1.1."
        kind = body.get("type") or "auto"
        if kind not in ("auto", *KINDS):
            return None, "Unknown router type."
        user = (body.get("user") or "").strip() or "admin"
        pw = body.get("password") or ""
        if not pw and host == host_of(cur["url"]):
            pw = cur["password"]
        return {"url": url, "host": host, "type": kind, "user": user, "password": pw}, None

    def _try_router(f: dict) -> dict:
        """Find which router answers and, for a supported one, log in and read from it once."""
        found = detect(f["url"])
        if not found["reachable"]:
            return {"ok": False, "error": f"Nothing answers at {f['host']}. Check the address and that this laptop "
                                          "is connected to that router's Wi-Fi."}
        kind = f["type"] if f["type"] != "auto" else ("zte" if found["kind"] == "zte" else "basic")
        res = {"ok": True, "kind": kind, "kind_name": KINDS[kind], "found": found["kind"], "url": found["url"]}
        if kind == "basic":
            res["note"] = ("This looks like a Huawei router. " if found["kind"] == "huawei" else
                           "Basic mode chosen. " if found["kind"] == "zte" else
                           "This router isn't one the app can log in to yet. ") +                 ("The app will run in basic mode: devices, internet quality, websites and speed tests work; line "
                 "readings, blocking and restart don't.")
            return res
        if found["kind"] != "zte":
            return {"ok": False, "error": "The router at that address isn't a ZTE H188A. Choose \"Auto-detect\" or "
                                          "\"Other router\"."}
        if not f["password"]:
            return {"ok": False, "error": "Enter the router's admin password (it's on the sticker under the router "
                                          "unless it was changed)."}
        r = ZteRouter(found["url"], f["user"], f["password"])
        try:
            r.login()
            info = r.device_info()
            line = r.dsl()
        except RouterError as e:
            msg = str(e)
            if "rejected" in msg or "locking" in msg:
                msg = "The router didn't accept that username or password. " + msg
            return {"ok": False, "error": msg}
        res.update(model=f"{info.get('ModelName', 'ZTE')} {info.get('HardwareVer', '')}".strip(),
                   line_up=bool(line.get("wan_connected")),
                   note="Logged in. The app can read the line, the devices and Wi-Fi traffic, and can block and restart.")
        return res

    @app.get("/api/router/config")
    def get_router_config():
        cur = router_config()
        return jsonify({"url": cur["url"].split("://", 1)[-1], "user": cur["user"], "type": cur["type"],
                        "has_password": bool(cur["password"]), "kind": col.router.kind,
                        "configured": col.router.kind == "basic" or bool(cur["password"]),
                        "kinds": KINDS, "status": col.status.get("router"), "error": col.status.get("router_error")})

    @app.post("/api/router/test")
    def test_router():
        f, err = _router_form(request.get_json(force=True) or {})
        if err:
            return jsonify({"ok": False, "error": err}), 400
        return jsonify(_try_router(f))

    @app.post("/api/router/config")
    def set_router_config():
        f, err = _router_form(request.get_json(force=True) or {})
        if err:
            return jsonify({"ok": False, "error": err}), 400
        res = _try_router(f)
        if not res["ok"]:
            return jsonify(res), 400
        url = res["url"]
        pw = f["password"] if res["kind"] == "zte" else ""
        save_env({"ROUTER_URL": url, "ROUTER_USER": f["user"], "ROUTER_PASSWORD": pw, "ROUTER_TYPE": res["kind"]})
        col.set_router(res["kind"], url, f["user"], pw)
        return jsonify(res)

    # ---------- updates ----------
    def _upd():
        return getattr(col, "updater", None)

    @app.get("/api/update")
    def get_update():
        u = _upd()
        if not u:
            return jsonify({"version": __version__, "available": False, "can_install": False, "enabled": False})
        return jsonify({**u.state, "enabled": u.enabled})

    @app.post("/api/update/check")
    def check_update():
        u = _upd()
        if not u:
            return jsonify({"ok": False, "error": "Updates aren't available in this mode."}), 400
        return jsonify({**u.check(), "enabled": u.enabled})

    @app.post("/api/update/install")
    def install_update():
        u = _upd()
        try:
            if not u:
                raise RuntimeError("Updates aren't available in this mode.")
            return jsonify({"ok": True, **u.install()})
        except RuntimeError as e:
            return jsonify({"ok": False, "error": str(e)}), 400

    @app.post("/api/router/restart")
    def restart_router():
        if not col.status.get("home", True):
            return jsonify({"ok": False, "error": "You're not on your home network."}), 400
        try:
            col.restart_router()
        except RouterError as e:
            return jsonify({"ok": False, "error": str(e)}), 400
        return jsonify({"ok": True})

    @app.get("/api/grades")
    def get_grades():
        span = RANGES.get(request.args.get("range", "24h"), 86400)
        now = time.time()
        rows = grade_history(store, now - span, now)
        # merge runs of the same verdict into segments, and add up time per verdict
        segs, totals = [], {}
        for r in rows:
            g = r["grade"]
            totals[g] = totals.get(g, 0) + 60
            if segs and segs[-1]["grade"] == g and segs[-1]["to"] == r["ts"]:
                segs[-1]["to"] += 60
                segs[-1]["where"][r["where_"]] = segs[-1]["where"].get(r["where_"], 0) + 1
            else:
                segs.append({"from": r["ts"], "to": r["ts"] + 60, "grade": g, "where": {r["where_"]: 1}})
        for s in segs:  # the most common reason inside the segment
            s["where"] = max(s["where"], key=s["where"].get)
        return jsonify({"since": now - span, "until": now, "segments": segs, "totals": totals})

    @app.get("/api/readings")
    def get_readings():
        from . import readings
        return jsonify(readings.build(col))

    @app.get("/api/report")
    def get_report():
        from . import report
        return report.build(float(request.args.get("hours", 24))), 200, {"Content-Type": "text/plain; charset=utf-8"}

    @app.post("/api/report/save")
    def save_report():
        from . import report
        p = report.save(report.build(float((request.get_json(silent=True) or {}).get("hours", 24))))
        try:
            os.startfile(p)  # opens in the default text/markdown viewer
        except OSError:
            pass
        return jsonify({"ok": True, "path": str(p)})

    @app.post("/api/speedtest")
    def run_speedtest():
        if speedtest.is_running():
            return jsonify({"running": True})
        threading.Thread(target=col.run_speedtest, daemon=True).start()
        return jsonify({"running": True})

    # ---------- events / settings ----------
    @app.get("/api/events")
    def events():
        limit = min(int(request.args.get("limit", 500)), 2000)
        v2 = float(store.get("quality_v2_since", "0") or 0)
        # 'internet' alerts from before the three-layer check were mostly false alarms (they pinged Google/Cloudflare)
        rows = store.q("SELECT * FROM events WHERE NOT (kind='internet' AND ts < ?) ORDER BY ts DESC LIMIT ?", (v2, limit))
        legacy = store.one("SELECT COUNT(*) n FROM events WHERE kind='internet' AND ts < ?", (v2,))["n"]
        return jsonify({"events": rows, "hidden_legacy": legacy, "v2_since": v2})

    @app.get("/api/settings")
    def get_settings():
        proc = psutil.Process(os.getpid())
        db = store.path
        size = sum(p.stat().st_size for p in db.parent.glob(db.name + "*") if p.exists())
        return jsonify({
            "paused": col.paused,
            "speedtest_every_h": float(store.get("speedtest_every_h", "0") or 0),
            "plan_mbps": float(store.get("plan_mbps", "30") or 0),
            "notify_new_devices": store.get("notify_new_devices", "1") == "1",
            "autostart": getattr(col, "autostart_get", lambda: False)(),
            "app_ram_mb": round(proc.memory_info().rss / 1e6, 1),
            "app_cpu": proc.cpu_percent(interval=0.1),
            "db_mb": round(size / 1e6, 2),
            "router": {**col.status, "url": col.router.url, "kind": col.router.kind,
                       "can": sorted(col.router.caps)},
            "this_mac": col.my_mac,
        })

    @app.post("/api/settings")
    def set_settings():
        body = request.get_json(force=True) or {}
        if "paused" in body:
            col.set_paused(bool(body["paused"]))
        if "plan_mbps" in body:
            store.set("plan_mbps", max(0.0, float(body["plan_mbps"] or 0)))
        if "speedtest_every_h" in body:
            store.set("speedtest_every_h", float(body["speedtest_every_h"]))
        if "notify_new_devices" in body:
            store.set("notify_new_devices", "1" if body["notify_new_devices"] else "0")
        if "update_check" in body:
            store.set("update_check", "1" if body["update_check"] else "0")
        if "autostart" in body and hasattr(col, "autostart_set"):
            col.autostart_set(bool(body["autostart"]))
        return get_settings()

    return app
