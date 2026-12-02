"""SQLite storage. One connection per thread; WAL so the UI can read while the collector writes."""
from __future__ import annotations

import sqlite3
import threading
import time
from pathlib import Path

SCHEMA = """
CREATE TABLE IF NOT EXISTS devices(
  mac TEXT PRIMARY KEY, hostname TEXT, alias TEXT, vendor TEXT, private INTEGER DEFAULT 0,
  kind TEXT DEFAULT 'unknown', ip TEXT, ipv6 TEXT, band TEXT, ssid TEXT,
  first_seen REAL, last_seen REAL, online INTEGER DEFAULT 0, last_active REAL,
  ssdp TEXT, ping_ms REAL, lease_expires REAL, trusted INTEGER DEFAULT 0, notes TEXT DEFAULT '');
CREATE TABLE IF NOT EXISTS sessions(id INTEGER PRIMARY KEY, mac TEXT, start REAL, end REAL);
CREATE INDEX IF NOT EXISTS sessions_mac ON sessions(mac, start);
-- byte deltas per poll; series: '2.4GHz', '5GHz', 'laptop'
CREATE TABLE IF NOT EXISTS traffic(ts REAL, series TEXT, down INTEGER, up INTEGER, secs REAL);
CREATE INDEX IF NOT EXISTS traffic_ts ON traffic(ts);
CREATE TABLE IF NOT EXISTS traffic_hour(hour INTEGER, series TEXT, down INTEGER, up INTEGER,
  PRIMARY KEY(hour, series));
CREATE TABLE IF NOT EXISTS quality(ts REAL, gw REAL, inet1 REAL, inet2 REAL, dns REAL);
CREATE INDEX IF NOT EXISTS quality_ts ON quality(ts);
CREATE TABLE IF NOT EXISTS dsl(ts REAL, down_kbps INTEGER, up_kbps INTEGER, down_max INTEGER, up_max INTEGER,
  snr_down REAL, snr_up REAL, att_down REAL, att_up REAL, crc_down INTEGER, crc_up INTEGER,
  fec INTEGER, retrains INTEGER, wan_up INTEGER, wan_uptime INTEGER);
CREATE INDEX IF NOT EXISTS dsl_ts ON dsl(ts);
-- website reachability: ms = TCP connect time to port 443, NULL = no answer
CREATE TABLE IF NOT EXISTS sites(ts REAL, site TEXT, ms REAL);
CREATE INDEX IF NOT EXISTS sites_ts ON sites(ts);
CREATE TABLE IF NOT EXISTS speedtests(ts REAL, down_mbps REAL, up_mbps REAL, ping_ms REAL, jitter_ms REAL, error TEXT);
CREATE TABLE IF NOT EXISTS events(ts REAL, kind TEXT, mac TEXT, message TEXT);
CREATE INDEX IF NOT EXISTS events_ts ON events(ts);
CREATE TABLE IF NOT EXISTS settings(key TEXT PRIMARY KEY, value TEXT);
-- connection verdict per minute (ts = minute start); grade "none" = nothing recorded that minute
CREATE TABLE IF NOT EXISTS grades(ts INTEGER PRIMARY KEY, grade TEXT, where_ TEXT);
"""

RAW_KEEP_DAYS = 7


class Store:
    def __init__(self, path: Path):
        self.path = path
        self.local = threading.local()
        self.write_lock = threading.Lock()
        with self.conn() as c:
            c.executescript(SCHEMA)

    def conn(self) -> sqlite3.Connection:
        c = getattr(self.local, "c", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA journal_mode=WAL")
            c.execute("PRAGMA synchronous=NORMAL")
            self.local.c = c
        return c

    def q(self, sql: str, args=()) -> list[dict]:
        return [dict(r) for r in self.conn().execute(sql, args).fetchall()]

    def one(self, sql: str, args=()):
        r = self.conn().execute(sql, args).fetchone()
        return dict(r) if r else None

    def x(self, sql: str, args=()):
        with self.write_lock:
            return self.conn().execute(sql, args)

    def many(self, sql: str, rows):
        with self.write_lock:
            c = self.conn()
            c.execute("BEGIN")
            c.executemany(sql, rows)
            c.execute("COMMIT")

    # settings
    def get(self, key: str, default=None):
        r = self.one("SELECT value FROM settings WHERE key=?", (key,))
        return r["value"] if r else default

    def set(self, key: str, value):
        self.x("INSERT INTO settings(key,value) VALUES(?,?) ON CONFLICT(key) DO UPDATE SET value=excluded.value",
               (key, str(value)))

    def event(self, kind: str, message: str, mac: str | None = None):
        self.x("INSERT INTO events VALUES(?,?,?,?)", (time.time(), kind, mac, message))

    def rollup(self):
        """Fold raw traffic older than RAW_KEEP_DAYS into hourly totals; trim other raw tables."""
        cutoff = time.time() - RAW_KEEP_DAYS * 86400
        with self.write_lock:
            c = self.conn()
            c.execute("BEGIN")
            c.execute("""INSERT INTO traffic_hour(hour, series, down, up)
                         SELECT CAST(ts/3600 AS INTEGER), series, SUM(down), SUM(up) FROM traffic WHERE ts < ?
                         GROUP BY 1, 2
                         ON CONFLICT(hour, series) DO UPDATE SET down = down + excluded.down, up = up + excluded.up""",
                      (cutoff,))
            c.execute("DELETE FROM traffic WHERE ts < ?", (cutoff,))
            c.execute("DELETE FROM quality WHERE ts < ?", (time.time() - 30 * 86400,))
            c.execute("DELETE FROM dsl WHERE ts < ?", (time.time() - 30 * 86400,))
            c.execute("DELETE FROM sites WHERE ts < ?", (time.time() - 30 * 86400,))
            c.execute("COMMIT")
