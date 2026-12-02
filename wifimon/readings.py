"""Every raw reading the app has, as the router or probe gave it, with what it means (the Readings tab)."""
from __future__ import annotations

import time

from .collector import SITES, _dur, crc_added


def _f(v, scale=1.0):
    try:
        return float(v) * scale
    except (TypeError, ValueError):
        return None


def _row(name, value, means, key="", cls="info"):
    """cls: ok / warn / bad = a verdict; info = a fact with no good or bad; unknown = can't be judged."""
    return {"name": name, "value": "–" if value in (None, "") else str(value), "key": key, "means": means, "cls": cls}


def _pair(a, b, unit, nd=1):
    if a is None and b is None:
        return None
    fmt = lambda v: "–" if v is None else f"{v:.{nd}f}"
    return f"{fmt(a)} / {fmt(b)} {unit}".rstrip()


def _mbps(bps):
    return None if bps is None else f"{bps / 1e6:.2f} Mbps"


def line_group(col) -> dict:
    ln, store = col.raw["line"], col.store
    if not ln:
        return {"title": "Phone line (VDSL)", "source": "Router", "ts": None, "rows": [],
                "note": "Waiting for the router's first line reading (once a minute)."}
    down, up = _f(ln.get("Downstream_current_rate")), _f(ln.get("Upstream_current_rate"))
    dmax, umax = _f(ln.get("Downstream_max_rate")), _f(ln.get("Upstream_max_rate"))
    snr_d, snr_u = _f(ln.get("Downstream_noise_margin"), .1), _f(ln.get("Upstream_noise_margin"), .1)
    plan = float(store.get("plan_mbps", "30") or 0)
    use = round(100 * down / dmax) if down and dmax else None
    crc_d = _f(ln.get("DownCrc_errors"))

    grow = lambda secs: crc_added(store, time.time() - secs)
    crc_day = grow(86400)
    crc_cls = None if crc_day is None else ("ok" if crc_day < 50 else "warn" if crc_day < 2000 else "bad")
    att = _f(ln.get("Downstream_attenuation"), .1)
    path = ln.get("Data_path", "")
    rows = [
        _row("Line status", ln.get("Status"), "Up means the router is in sync with WE's equipment in the street cabinet or exchange.",
             "Status", "ok" if ln.get("Status") == "Up" else "bad"),
        _row("Technology", ln.get("Module_type"), "The kind of phone-line internet. VDSL2 is the faster DSL, used on shorter lines.", "Module_type"),
        _row("VDSL2 profile", ln.get("CurrentProfile"),
             "The set of frequencies the line may use. Profile 17a allows well over 30 Mbps, so it is not what limits your speed.",
             "CurrentProfile", "ok"),
        _row("Encapsulation", ln.get("tLinkEncapsulationUsed"),
             "How data is packed onto the line. PTM (G.993.2 Annex K) is the normal VDSL2 method.", "tLinkEncapsulationUsed",
             "ok" if "PTM" in (ln.get("tLinkEncapsulationUsed") or "") else "info"),
        _row("Sync speed (down / up)", _pair(down and down / 1000, up and up / 1000, "Mbps"),
             f"The speed your router and WE's equipment agreed on. Nothing on your line can go faster than this. "
             f"Your plan is {plan:g} Mbps down.", "Downstream_current_rate / Upstream_current_rate",
             None if not down else ("ok" if down / 1000 >= plan * 0.9 else "warn")),
        _row("Attainable speed (down / up)", _pair(dmax and dmax / 1000, umax and umax / 1000, "Mbps"),
             "What the copper could carry right now with its current noise. When this is well above the sync speed while the "
             "noise margin stays high, WE's settings are holding the speed back, not the wire.",
             "Downstream_max_rate / Upstream_max_rate", None if not dmax else ("ok" if dmax / 1000 >= plan * 0.9 else "warn")),
        _row("Sync as share of attainable", None if use is None else f"{use}%",
             "Usually 90–100% when the line is allowed its full speed. Much lower means a speed cap on WE's side "
             "(the port's profile, or an automatic slow-down after errors).", "", None if use is None else ("ok" if use >= 85 else "warn")),
        _row("Noise margin (down / up)", _pair(snr_d, snr_u, "dB"),
             "Spare signal above the noise. 6 dB is the usual target; 10 dB or more is healthy; under 6 dB the line may drop. "
             "A high margin together with a low sync speed means the speed was capped, not lost to noise.",
             "Downstream_noise_margin / Upstream_noise_margin (×0.1 dB)",
             None if snr_d is None else ("ok" if snr_d >= 6 else "bad")),
        _row("Attenuation (down / up)", _pair(_f(ln.get("Downstream_attenuation"), .1), _f(ln.get("Upstream_attenuation"), .1), "dB"),
             "How much signal the copper loses between WE's equipment and your router. It grows with cable length; "
             "under about 20 dB is a short line for VDSL2.", "Downstream_attenuation / Upstream_attenuation (×0.1 dB)",
             None if att is None else ("ok" if att < 30 else "warn" if att < 45 else "bad")),
        _row("Transmit power (down / up)", _pair(_f(ln.get("Downstream_power"), .1), _f(ln.get("Upstream_power"), .1), "dBm"),
             "How loudly WE's equipment (down) and your router (up) send. Reported by the router; mostly useful to a technician.",
             "Downstream_power / Upstream_power (×0.1 dBm)"),
        _row("Data path", path,
             "Fast means no interleaving: the lowest delay, but a short burst of electrical noise is not spread out and "
             "corrected, so it turns straight into a damaged (lost) packet. Interleaved trades a few ms of delay for "
             "that protection." if "Fast" in path else "Interleaved spreads data out so short noise bursts can be corrected, "
             "at the cost of a few ms of delay.", "Data_path",
             ("warn" if crc_day else "ok") if "Fast" in path else "ok"),
        _row("Interleave delay (down / up)", _pair(_f(ln.get("DownInterleaveDelay")), _f(ln.get("UpInterleaveDelay")), "ms", 0),
             "Extra delay added by interleaving. 0 ms means it is off.", "DownInterleaveDelay / UpInterleaveDelay"),
        _row("Interleave depth (down / up)", _pair(_f(ln.get("DownInterleavedepth")), _f(ln.get("UpInterleaveDepth")), "", 0),
             "1 means interleaving is off.", "DownInterleavedepth / UpInterleaveDepth"),
        _row("Impulse noise protection (down / up)", _pair(_f(ln.get("DownstreamInp")), _f(ln.get("UpstreamInp")), "(router units)", 0),
             "How long a noise burst the line can survive without errors. The router's raw number; its scale isn't documented, "
             "so compare it only with itself over time.", "DownstreamInp / UpstreamInp", "unknown"),
        _row("CRC errors (down / up)", _pair(crc_d, _f(ln.get("UpCrc_errors")), "", 0),
             "Blocks of data that arrived damaged and were thrown away, counted since the line last connected. Each one "
             "means lost packets. A count that climbs while you have trouble points at the copper; a flat count during "
             "trouble points past the street cabinet.", "DownCrc_errors / UpCrc_errors",
             None if crc_d is None else "ok" if crc_d == 0 else crc_cls),
        _row("CRC errors added (last hour / 24 h)", _pair(grow(3600), grow(86400), "", 0),
             "How fast that count is growing, from the app's minute-by-minute readings. Under about 50 a day is clean; "
             "hundreds a day means noise or a weak joint is damaging data now and then.", "", crc_cls),
        _row("FEC corrections (router / WE side)", _pair(_f(ln.get("Fec_errors")), _f(ln.get("Atuc_fec_errors")), "", 0),
             "Errors that error-correction fixed before they caused damage. 0 means none were corrected, or this router "
             "doesn't count them.", "Fec_errors / Atuc_fec_errors"),
        _row("Line retrains", ln.get("Link_retrain"),
             "How many times the line dropped and re-synced since the router started. Each one is a short outage.", "Link_retrain", None if _f(ln.get("Link_retrain")) is None else
             ("ok" if _f(ln.get("Link_retrain")) <= 1 else "warn" if _f(ln.get("Link_retrain")) <= 5 else "bad")),
        _row("Showtime counter", None if _f(ln.get("Showtime_start")) is None else _dur(_f(ln.get("Showtime_start"))),
             "The router's own 'showtime' counter, roughly how long the line has been in sync. It doesn't match the "
             "connection time exactly, so treat it as approximate.", "Showtime_start (seconds)"),
    ]
    return {"title": "Phone line (VDSL)", "source": "Router, every minute", "ts": col.raw["ts"], "rows": rows}


def wan_group(col) -> dict:
    w = col.raw["wan"]
    up = _f(w.get("UpTime"))
    rows = [
        _row("Connection type", w.get("TransType") or w.get("wantype"),
             "How the router logs in to WE. PPPoE uses your account name and password over the line.", "TransType"),
        _row("Status", w.get("ConnStatus"), "Connected means WE accepted the login and the router has internet.", "ConnStatus",
             "ok" if w.get("ConnStatus") == "Connected" else "bad"),
        _row("Connected for", None if up is None else _dur(up),
             "Time since the router last logged in to WE. It resets after a router restart, a line drop, or when WE "
             "disconnects the session.", "UpTime (seconds)", None if up is None else ("ok" if up >= 3600 else "warn")),
        _row("Last connection error", w.get("ConnError"), "The router's code for the last failed login, if any.", "ConnError",
             "ok" if w.get("ConnError") in ("ERROR_NONE", "", None) else "warn"),
        _row("Public IP address", w.get("IPAddress"), "The address WE gave your home on the internet. It may change after each reconnect.",
             "IPAddress"),
        _row("WE's gateway", w.get("GateWay"), "WE's router at the other end of your login session.", "GateWay"),
        _row("DNS servers", ", ".join(x for x in (w.get("DNS1"), w.get("DNS2"), w.get("DNS3")) if x and x != "0.0.0.0") or None,
             "Where website names are looked up (given by WE).", "DNS1 / DNS2 / DNS3"),
        _row("MTU", w.get("MTU"), "The largest packet the connection carries. 1492 is normal for PPPoE.", "MTU",
             "ok" if w.get("MTU") == "1492" else "info"),
        _row("NAT", {"1": "On", "0": "Off"}.get(w.get("IsNAT"), w.get("IsNAT")),
             "On means all your devices share the one public address.", "IsNAT"),
        _row("IPv6 address", w.get("Gua1") if w.get("Gua1") not in ("", "::") else "none given",
             "Your home's IPv6 address, if WE gives one.", "Gua1"),
    ]
    return {"title": "Internet connection (PPPoE)", "source": "Router, every minute", "ts": col.raw["ts"], "rows": rows}


def router_group(col) -> dict:
    i, st = col.devinfo, col.status
    rows = [
        _row("Model", i.get("ModelName"), "The router WE supplied.", "ModelName"),
        _row("Firmware", i.get("SoftwareVer"), "The router's software version (_TE = Telecom Egypt build).", "SoftwareVer"),
        _row("Hardware version", i.get("HardwareVer"), "", "HardwareVer"),
        _row("App can read the router", st.get("router"), "ok means the app is logged in and reading data.", "",
             "ok" if st.get("router") == "ok" else "bad"),
        _row("Last router error", st.get("router_error") or None, "The last problem the app had talking to the router.", "", "warn" if st.get("router_error") else "ok"),
        _row("Last read", None if not st.get("last_poll") else time.strftime("%H:%M:%S", time.localtime(st["last_poll"])),
             "When the app last got data from the router (every 5 s).", "",
             None if not st.get("last_poll") else ("ok" if time.time() - st["last_poll"] < 30 else "warn")),
    ]
    return {"title": "Router", "source": "Router", "ts": st.get("last_poll"), "rows": rows}


def wifi_group(col) -> dict:
    rows = []
    for key, s in sorted(col.live.get("series", {}).items()):
        if key == "laptop":
            continue
        rows.append(_row(f"{key} band", f"{s.get('ssid', '')} · channel {s.get('channel', '–')}",
                         "The network name and radio channel the router uses on this band.", "ESSID / ChannelInUsed"))
        rows.append(_row(f"{key} traffic now (down / up)", f"{_mbps(s.get('down_bps'))} / {_mbps(s.get('up_bps'))}",
                         "Everything every device on this band is moving right now, from the router's counters. "
                         "The router does not count per device.", "TotalBytesSent / TotalBytesReceived"))
    lap = col.live.get("series", {}).get("laptop")
    if lap:
        rows.append(_row("This laptop now (down / up)", f"{_mbps(lap.get('down_bps'))} / {_mbps(lap.get('up_bps'))}",
                         "This laptop's own network card.", ""))
    rows.append(_row("Laptop is on", col.status.get("ssid"), "The Wi-Fi network this laptop is connected to.", "",
                     "ok" if col.status.get("home") else "warn"))
    return {"title": "Wi-Fi", "source": "Router, every 5 s", "ts": col.live.get("ts"), "rows": rows}


def probes_group(col) -> dict:
    q = col.store.one("SELECT * FROM quality ORDER BY ts DESC LIMIT 1") or {}
    ms = lambda v: None if v is None else f"{v:.1f} ms"
    no = "no answer"

    def grade(v, good, fair):
        return "bad" if v is None else "ok" if v < good else "warn" if v < fair else "bad"
    rows = [
        _row("Laptop → router", ms(q.get("gw")) or no,
             "Ping to the router. This is your Wi-Fi only. Under 5 ms is normal; no answer means a Wi-Fi problem.",
             "quality.gw", grade(q.get("gw"), 10, 50)),
        _row("Home → WE's edge router", ms(q.get("inet2")) or no,
             f"Ping to WE's first router after your line ({col.isp_edge or 'not found yet'}). This covers the phone line, "
             "the street cabinet and WE's local network. Under 30 ms is normal for VDSL; no answer = a lost packet.", "quality.inet2",
             grade(q.get("inet2"), 30, 100)),
        _row("Fastest website", ms(q.get("inet1")) or no,
             "The quickest connection to any of the websites in the latest round (TCP connect on port 443). Under 80 ms is good.",
             "quality.inet1", grade(q.get("inet1"), 80, 200)),
        _row("Name lookup (DNS)", ms(q.get("dns")) or no,
             "Time to look up www.facebook.com. Under 1 ms means the answer came from the laptop's own cache.", "quality.dns",
             grade(q.get("dns"), 100, 500)),
    ]
    return {"title": "Measured by this app", "source": "Every 10 s", "ts": q.get("ts"), "rows": rows}


def sites_group(col) -> dict:
    rows = []
    for name, host in SITES:
        v = col.sites_now.get(name)
        ip = col.site_ips.get(name)
        rows.append(_row(name, f"{v:.0f} ms" if v is not None else ("no answer" if ip else "name not found"),
                         f"{host} at {ip or '?'}: time to open a connection on port 443.", "sites.ms",
                         ("ok" if v < 150 else "warn") if v is not None else "bad"))
    return {"title": "Websites (latest round)", "source": "Every 30 s", "ts": col.store.one("SELECT MAX(ts) t FROM sites")["t"],
            "rows": rows}


def speed_group(col) -> dict:
    t = col.store.one("SELECT * FROM speedtests ORDER BY ts DESC LIMIT 1")
    if not t:
        return {"title": "Last speed test", "source": "Cloudflare", "ts": None, "rows": [], "note": "No speed test run yet."}
    line = col.store.one("SELECT down_kbps FROM dsl ORDER BY ts DESC LIMIT 1") or {}
    sync = (line.get("down_kbps") or 0) / 1000
    share = None if t["error"] or not sync else t["down_mbps"] / sync
    rows = [_row("Result", "failed" if t["error"] else f"{t['down_mbps']:.1f} down / {t['up_mbps']:.1f} up Mbps",
                 "Real download and upload speed to Cloudflare. About 80–90% of the line's sync speed is the most you can get; "
                 "other devices using the internet at the same time lower it.",
                 "speedtests.down_mbps / up_mbps", "bad" if t["error"] else None if share is None else
                 "ok" if share >= 0.7 else "warn" if share >= 0.4 else "bad"),
            _row("Ping / jitter", None if t["error"] else f"{t['ping_ms']} / {t['jitter_ms']} ms",
                 "Response time during the test, and how much it varied. Under 100 ms and 20 ms is fine for calls.",
                 "speedtests.ping_ms / jitter_ms", None if t["error"] else
                 "ok" if (t["ping_ms"] or 999) < 100 and (t["jitter_ms"] or 999) < 20 else "warn"),
            _row("Error", t["error"] or "none", "Why the test failed.", "speedtests.error", "bad" if t["error"] else "ok")]
    return {"title": "Last speed test", "source": "Cloudflare", "ts": t["ts"], "rows": rows}


def build(col) -> list[dict]:
    if col.router.kind == "basic":
        basic = {"title": "Router readings", "source": "Basic mode", "ts": None, "rows": [],
                 "note": "The app doesn't log in to this router (basic mode), so the phone line, the internet login and "
                         "the Wi-Fi band readings aren't available. Everything below is measured by this laptop."}
        return [basic, probes_group(col), sites_group(col), speed_group(col)]
    return [line_group(col), wan_group(col), probes_group(col), sites_group(col), wifi_group(col), router_group(col),
            speed_group(col)]
