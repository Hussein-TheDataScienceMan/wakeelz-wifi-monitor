"""Network probes that need no admin rights: ICMP ping via Windows' IcmpSendEcho,
SSDP discovery (TVs, consoles, speakers announce themselves), MAC vendor lookup."""
from __future__ import annotations

import ctypes
import ctypes.wintypes as wt
import re
import socket
import threading
import time
import urllib.request
from pathlib import Path

# ---------------- ping ----------------
_iphlp = ctypes.windll.iphlpapi
_iphlp.IcmpCreateFile.restype = wt.HANDLE
_iphlp.IcmpSendEcho.argtypes = [wt.HANDLE, wt.DWORD, ctypes.c_void_p, wt.WORD, ctypes.c_void_p,
                               ctypes.c_void_p, wt.DWORD, wt.DWORD]
_iphlp.IcmpCloseHandle.argtypes = [wt.HANDLE]


class _ICMP_ECHO_REPLY(ctypes.Structure):
    _fields_ = [("Address", wt.DWORD), ("Status", wt.DWORD), ("RoundTripTime", wt.DWORD),
                ("DataSize", wt.WORD), ("Reserved", wt.WORD), ("Data", ctypes.c_void_p),
                ("Ttl", ctypes.c_ubyte), ("Tos", ctypes.c_ubyte), ("Flags", ctypes.c_ubyte),
                ("OptionsSize", ctypes.c_ubyte), ("OptionsData", ctypes.c_void_p)]


def ping(host: str, timeout_ms: int = 1000) -> float | None:
    """Round-trip time in ms, or None if no reply."""
    try:
        addr = int.from_bytes(socket.inet_aton(socket.gethostbyname(host)), "little")
    except OSError:
        return None
    h = _iphlp.IcmpCreateFile()
    try:
        payload = b"wifimon-probe"
        buf = ctypes.create_string_buffer(ctypes.sizeof(_ICMP_ECHO_REPLY) + len(payload) + 8)
        t0 = time.perf_counter()
        n = _iphlp.IcmpSendEcho(h, addr, payload, len(payload), None, buf, len(buf), timeout_ms)
        if n == 0:
            return None
        rep = _ICMP_ECHO_REPLY.from_buffer(buf)
        if rep.Status != 0:
            return None
        # RoundTripTime has 1 ms resolution; use the wall clock when it says 0
        return float(rep.RoundTripTime) or round((time.perf_counter() - t0) * 1000, 2)
    finally:
        _iphlp.IcmpCloseHandle(h)


class _IP_OPTION_INFORMATION(ctypes.Structure):
    _fields_ = [("Ttl", ctypes.c_ubyte), ("Tos", ctypes.c_ubyte), ("Flags", ctypes.c_ubyte),
                ("OptionsSize", ctypes.c_ubyte), ("OptionsData", ctypes.c_void_p)]


IP_TTL_EXPIRED_TRANSIT = 11013


def hop(dest: str, ttl: int, timeout_ms: int = 1000) -> str | None:
    """Address of the router `ttl` hops away on the path to dest (one traceroute step)."""
    try:
        addr = int.from_bytes(socket.inet_aton(socket.gethostbyname(dest)), "little")
    except OSError:
        return None
    h = _iphlp.IcmpCreateFile()
    try:
        opt = _IP_OPTION_INFORMATION(Ttl=ttl)
        payload = b"wifimon-hop"
        buf = ctypes.create_string_buffer(ctypes.sizeof(_ICMP_ECHO_REPLY) + len(payload) + 8)
        n = _iphlp.IcmpSendEcho(h, addr, payload, len(payload), ctypes.byref(opt), buf, len(buf), timeout_ms)
        if n == 0:
            return None
        rep = _ICMP_ECHO_REPLY.from_buffer(buf)
        if rep.Status not in (0, IP_TTL_EXPIRED_TRANSIT):
            return None
        return socket.inet_ntoa(rep.Address.to_bytes(4, "little"))
    finally:
        _iphlp.IcmpCloseHandle(h)


def _is_public(ip: str) -> bool:
    a, b = (int(x) for x in ip.split(".")[:2])
    return not (a == 10 or a == 127 or (a == 172 and 16 <= b <= 31) or (a == 192 and b == 168)
                or (a == 100 and 64 <= b <= 127) or a == 169)


def find_isp_edge(dest: str = "213.19.202.134", max_ttl: int = 10) -> str | None:
    """First public router on the way out: the edge of the provider's network.
    Pinging it measures the home line + the provider's access network, nothing beyond."""
    for ttl in range(2, max_ttl + 1):
        ip = hop(dest, ttl)
        if ip and _is_public(ip) and ping(ip, 800) is not None:
            return ip
    return None


def tcp_ping(host: str, port: int = 443, timeout: float = 1.5) -> float | None:
    """TCP connect time in ms; used when a network drops ICMP."""
    t0 = time.perf_counter()
    try:
        socket.create_connection((host, port), timeout=timeout).close()
    except OSError:
        return None
    return round((time.perf_counter() - t0) * 1000, 1)


def dns_time(name: str = "www.google.com") -> float | None:
    t0 = time.perf_counter()
    try:
        socket.getaddrinfo(name, 443)
    except OSError:
        return None
    return round((time.perf_counter() - t0) * 1000, 1)


# ---------------- SSDP ----------------
def ssdp_scan(wait: float = 3.0) -> dict[str, dict]:
    """Return {ip: {"server":..., "location":...}} for devices answering SSDP."""
    msg = ("M-SEARCH * HTTP/1.1\r\nHOST: 239.255.255.250:1900\r\nMAN: \"ssdp:discover\"\r\n"
           "MX: 2\r\nST: ssdp:all\r\n\r\n").encode()
    s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM, socket.IPPROTO_UDP)
    s.settimeout(0.5)
    out: dict[str, dict] = {}
    try:
        s.sendto(msg, ("239.255.255.250", 1900))
        end = time.time() + wait
        while time.time() < end:
            try:
                data, (ip, _) = s.recvfrom(4096)
            except socket.timeout:
                continue
            hdr = {k.lower(): v.strip() for k, v in re.findall(r"^([A-Za-z-]+):(.*)$", data.decode(errors="ignore"), re.M)}
            d = out.setdefault(ip, {})
            d.setdefault("server", hdr.get("server", ""))
            if "location" in hdr:
                d.setdefault("location", hdr["location"])
    finally:
        s.close()
    for ip, d in out.items():
        loc = d.get("location")
        if not loc:
            continue
        try:
            xml = urllib.request.urlopen(loc, timeout=2).read(65536).decode(errors="ignore")
        except Exception:
            continue
        for tag in ("friendlyName", "manufacturer", "modelName", "modelNumber", "deviceType"):
            m = re.search(rf"<{tag}>([^<]*)</{tag}>", xml)
            if m:
                d[tag] = m.group(1).strip()
    return out


# ---------------- MAC vendor ----------------
MANUF_URL = "https://www.wireshark.org/download/automated/data/manuf"


class Vendors:
    def __init__(self, path: Path):
        self.path = path
        self.table: dict[str, str] = {}
        self._load()

    def _load(self):
        if not self.path.exists():
            return
        t = {}
        for line in self.path.read_text(encoding="utf-8", errors="ignore").splitlines():
            if not line or line[0] == "#":
                continue
            parts = line.split("\t")
            if len(parts) >= 2 and len(parts[0]) == 8:  # plain 24-bit OUIs
                t[parts[0].upper()] = (parts[2] if len(parts) > 2 else parts[1]).strip()
        self.table = t

    def ensure(self):
        """Download the vendor list once; retried by the caller later if offline."""
        if self.table:
            return True
        try:
            req = urllib.request.Request(MANUF_URL, headers={"User-Agent": "wifimon"})
            data = urllib.request.urlopen(req, timeout=60).read()
            self.path.write_bytes(data)
            self._load()
        except Exception:
            return False
        return bool(self.table)

    def lookup(self, mac: str) -> str:
        return self.table.get(mac.upper().replace("-", ":")[:8], "")


def is_private_mac(mac: str) -> bool:
    """Phones randomise their Wi-Fi MAC per network; those set the 'locally administered' bit."""
    return bool(int(mac.replace("-", ":").split(":")[0], 16) & 0x02)


def guess_type(name: str, vendor: str, ssdp: dict | None) -> str:
    text = " ".join([name or "", vendor or "", *(ssdp or {}).values()]).lower()
    rules = [
        ("tv", r"tv|webos|tizen|bravia|roku|chromecast|fire ?tv|android ?tv|smart ?tv|mediarenderer"),
        ("console", r"playstation|xbox|nintendo|ps[45]"),
        ("phone", r"iphone|android|galaxy|pixel|oneplus|realme|redmi|xiaomi|oppo|vivo|huawei|honor|nokia|motorola|phone|sm-[a-z]"),
        ("tablet", r"ipad|tablet|tab"),
        ("laptop", r"book|laptop|thinkpad|elitebook|latitude|surface"),
        ("computer", r"desktop|pc|imac|mac-?mini|workstation|win"),
        ("speaker", r"echo|alexa|sonos|homepod|nest|speaker"),
        ("camera", r"cam|ipc|hikvision|dahua|ezviz"),
        ("printer", r"printer|epson|canon|brother|hp-?[a-z0-9]*print"),
    ]
    for kind, rx in rules:
        if re.search(rx, text):
            return kind
    return "unknown"


