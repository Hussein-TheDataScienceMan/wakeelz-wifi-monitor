"""Plain-text network report from the recorded history.

    .venv\\Scripts\\python -m wifimon.report            # last 24 h
    .venv\\Scripts\\python -m wifimon.report --hours 6
    .venv\\Scripts\\python -m wifimon.report --hours 48 --save   # also writes data/reports/<date>.md

Reads data/wifimon.db read-only; safe to run while the app is recording.
"""
from __future__ import annotations

import argparse
import sqlite3
import statistics as st
import time
from datetime import datetime
from pathlib import Path

from .collector import in_spans, jitter, settling

from .paths import APP_NAME, DATA  # noqa: E402

DB = DATA / "wifimon.db"
REPORTS = DATA / "reports"


def _t(ts: float) -> str:
    return datetime.fromtimestamp(ts).strftime("%a %d %b %H:%M")


def _dur(s: float) -> str:
    s = int(s)
    if s < 120:
        return f"{s} s"
    if s < 7200:
        return f"{s // 60} min"
    return f"{s // 3600} h {s % 3600 // 60} min"


def _pct(a, b):
    return f"{100 * a / b:.0f}%" if b else "–"


def build(hours: float = 24, db: Path = DB) -> str:
    c = sqlite3.connect(f"file:{db}?mode=ro", uri=True)
    c.row_factory = sqlite3.Row
    now = time.time()
    since = now - hours * 3600
    out = [f"# {APP_NAME} report", f"{_t(since)} → {_t(now)} ({hours:g} h). Generated {_t(now)}.", ""]

    # ---- coverage: how much of the window was actually recorded at home
    q = c.execute("SELECT ts, gw, inet1, inet2, dns FROM quality WHERE ts >= ? ORDER BY ts", (since,)).fetchall()
    prev = c.execute("SELECT MAX(ts) FROM quality WHERE ts < ?", (since,)).fetchone()[0]
    wake = settling([prev or 0] + [r["ts"] for r in q])  # first minute after each gap: laptop waking, not the line
    out += ["## Recording coverage",
            f"- {len(q)} quality samples (every 10 s ⇒ {_dur(len(q) * 10)} recorded of {_dur(hours * 3600)})."]
    gaps = [(a["ts"], b["ts"]) for a, b in zip(q, q[1:]) if b["ts"] - a["ts"] > 120]
    for a, b in gaps[:10]:
        out.append(f"- Gap {_t(a)} → {_t(b)} ({_dur(b - a)}): app paused, laptop asleep/off or away from home.")
    out.append("")

    # ---- line to the provider
    out.append("## Your line (home → provider's edge router)")
    v2 = c.execute("SELECT value FROM settings WHERE key='quality_v2_since'").fetchone()
    v2 = float(v2[0]) if v2 else now
    if v2 > since:
        out.append(f"- (Line measurement started {_t(v2)}; before that the app pinged Google/Cloudflare instead.)")
    qm = [r for r in q if not in_spans(r["ts"], wake)]
    edge = [r["inet2"] for r in qm if r["ts"] >= v2]
    got = [v for v in edge if v is not None]
    if edge:
        out.append(f"- Answered {len(got)}/{len(edge)} pings ({_pct(len(got), len(edge))}); "
                   f"loss {_pct(len(edge) - len(got), len(edge))}.")
        if got:
            jit = jitter(got)
            out.append(f"- Latency median {st.median(got):.0f} ms, 90th pct {sorted(got)[int(len(got) * .9)]:.0f} ms, "
                       f"jitter {jit:.1f} ms.")
        gw = [r["gw"] for r in qm if r["gw"] is not None]
        out.append(f"- Laptop → router (Wi-Fi): median {st.median(gw):.0f} ms, loss "
                   f"{_pct(len(qm) - len(gw), len(qm))}." if gw else "- Laptop → router: no answers.")
    else:
        out.append("- No data.")
    out.append("")

    # ---- websites
    out.append("## Websites (TCP connect to port 443, every 30 s)")
    has_sites = c.execute("SELECT 1 FROM sqlite_master WHERE name='sites'").fetchone()
    from .collector import SITES
    _SITES = [n for n, _ in SITES]
    wake_sql = "".join(" AND NOT (ts >= ? AND ts < ?)" for _ in wake)
    rows = c.execute(f"""SELECT site, COUNT(*) n, SUM(ms IS NOT NULL) ok, AVG(ms) avg
                        FROM sites WHERE ts >= ? AND site IN ({','.join('?' * len(_SITES))}) {wake_sql} GROUP BY site ORDER BY ok*1.0/n""", (since, *_SITES, *[t for sp in wake for t in sp])).fetchall() if has_sites else []
    if rows:
        out.append("| Site | Reachable | Avg connect |")
        out.append("|---|---|---|")
        for r in rows:
            out.append(f"| {r['site']} | {_pct(r['ok'], r['n'])} ({r['ok']}/{r['n']}) | "
                       f"{'–' if r['avg'] is None else str(round(r['avg'])) + ' ms'} |")
        dead = [r["site"] for r in rows if r["ok"] == 0]
        fine = [r["site"] for r in rows if r["n"] and r["ok"] / r["n"] > .95]
        if dead and fine:
            out.append("")
            out.append(f"**Pattern:** {', '.join(dead)} never answered while {', '.join(fine)} worked almost always. "
                       "That is a routing fault inside the provider's network (their path to those companies), "
                       "not the home line or Wi-Fi.")
    else:
        out.append("- No website checks in this window (feature added 28 Nov 2026).")
    out.append("")

    # ---- line stats
    out.append("## Phone line (router's DSL stats)")
    d = c.execute("SELECT * FROM dsl WHERE ts >= ? ORDER BY ts", (since,)).fetchall()
    if d:
        f, l = d[0], d[-1]
        out.append(f"- Sync now {l['down_kbps'] / 1000:.1f} / {l['up_kbps'] / 1000:.1f} Mbps "
                   f"(line could carry {l['down_max'] / 1000:.1f} / {l['up_max'] / 1000:.1f}).")
        out.append(f"- Noise margin {l['snr_down']:.1f} / {l['snr_up']:.1f} dB (min in window "
                   f"{min(r['snr_down'] for r in d if r['snr_down'] is not None):.1f}); attenuation {l['att_down']:.1f} dB.")
        out.append(f"- CRC errors {f['crc_down']}→{l['crc_down']} down, {f['crc_up']}→{l['crc_up']} up; "
                   f"FEC {f['fec']}→{l['fec']}; line retrains {f['retrains']}→{l['retrains']}.")
        drops = sum(1 for a, b in zip(d, d[1:]) if b["wan_uptime"] < a["wan_uptime"])
        down = sum(1 for r in d if not r["wan_up"])
        out.append(f"- Internet (PPPoE) session reconnected {drops} time(s); router reported no internet link in "
                   f"{down} of {len(d)} minute checks.")
        speeds = sorted({(r["down_kbps"], r["up_kbps"]) for r in d})
        if len(speeds) > 1:
            out.append(f"- Sync speed changed during the window: {', '.join(f'{a/1000:.1f}/{b/1000:.1f}' for a, b in speeds)} Mbps.")
    else:
        out.append("- No data.")
    out.append("")

    # ---- speed tests
    tests = c.execute("SELECT * FROM speedtests WHERE ts >= ? ORDER BY ts", (since,)).fetchall()
    if tests:
        out.append("## Speed tests")
        for t in tests:
            out.append(f"- {_t(t['ts'])}: " + (f"failed ({(t['error'] or '')[:80]})" if t["error"] else
                       f"{t['down_mbps']:.1f} down / {t['up_mbps']:.1f} up Mbps, ping {t['ping_ms']} ms"))
        out.append("")

    # ---- events
    ev = c.execute("SELECT * FROM events WHERE ts >= ? ORDER BY ts", (since,)).fetchall()
    out.append("## Events")
    outages = [e for e in ev if e["kind"] == "internet" and e["ts"] >= v2]
    if outages:
        out.append(f"- {len(outages)} full outages (no website reachable ≥ 20 s).")
    old = sum(1 for e in ev if e["kind"] == "internet" and e["ts"] < v2)
    if old:
        out.append(f"- {old} older 'internet unreachable' alerts from the first version's check are left out "
                   "(it pinged Google/Cloudflare, which WE couldn't reach, so most were false alarms).")
    keep = [e for e in ev if e["kind"] != "internet"]
    for e in keep[-60:]:
        out.append(f"- {_t(e['ts'])} — {e['message']}")
    out.append("")

    # ---- devices
    out.append("## Devices seen in this window")
    for r in c.execute("""SELECT * FROM devices WHERE last_seen >= ? ORDER BY ip""", (since,)).fetchall():
        name = r["alias"] or r["hostname"] or "(no name)"
        out.append(f"- {r['ip'] or '?':14} {name} — {r['mac']}{' (private MAC)' if r['private'] else ''}"
                   f"{', ' + r['vendor'] if r['vendor'] else ''}, {r['band'] or '?'}, first seen {_t(r['first_seen'])}"
                   f"{'' if r['online'] else ', last seen ' + _t(r['last_seen'])}")
    c.close()
    return "\n".join(out) + "\n"


def save(text: str) -> Path:
    REPORTS.mkdir(parents=True, exist_ok=True)
    p = REPORTS / f"report-{datetime.now():%Y-%m-%d-%H%M}.md"
    p.write_text(text, encoding="utf-8")
    return p


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--hours", type=float, default=24)
    ap.add_argument("--save", action="store_true")
    a = ap.parse_args()
    text = build(a.hours)
    print(text)
    if a.save:
        print(f"Saved to {save(text)}")
