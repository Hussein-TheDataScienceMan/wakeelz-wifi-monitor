"""Router access. Full support: ZTE ZXHN H188A (WE's standard VDSL router). Any other router runs in basic mode
(no router login: devices come from this laptop's network table; line, blocking and restart are not available).

Client for the ZTE ZXHN H188A (V6) web interface.

How the firmware works (found by reading its web UI):
- Login: GET login_entry -> sess_token; GET login_token -> random; POST
  Password = sha256(password + random).
- Data: a page's data (menuData) is only served right after its view (menuView)
  was opened in the same session, so every read opens the view first.
- Writes: POST to the data URL with IF_ACTION=Apply|Delete, the form fields,
  _sessionTOKEN, and a "Check" header = sha256(body).
"""
from __future__ import annotations

import hashlib
import html
import ipaddress
import subprocess
import re
import threading
import time
import urllib.parse

import requests
import urllib3

urllib3.disable_warnings()


class RouterError(Exception):
    pass


class LoginError(RouterError):
    pass


class Unsupported(RouterError):
    """This router type can't do that from the app."""


KINDS = {"zte": "ZTE ZXHN H188A", "basic": "Other router (basic mode)"}


def host_of(url: str) -> str:
    return urllib.parse.urlparse(url if "://" in url else "https://" + url).hostname or ""


def normalise_url(addr: str) -> str:
    addr = (addr or "").strip().rstrip("/")
    return addr if "://" in addr else "https://" + addr


def is_home_address(host: str) -> bool:
    """Only a private (home network) IP address: the saved password must never go to an internet host."""
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return ip.is_private and not ip.is_loopback and not ip.is_link_local


def detect(url: str, timeout: float = 5) -> dict:
    """Which router answers at this address: {"reachable", "kind": zte|huawei|unknown, "url"}."""
    host = host_of(url)
    for base in (f"https://{host}", f"http://{host}"):
        s = requests.Session()
        s.verify = False
        try:
            r = s.get(base + "/?_type=loginData&_tag=login_entry", timeout=timeout)
        except requests.RequestException:
            continue
        try:
            if "sess_token" in r.json():
                return {"reachable": True, "kind": "zte", "url": base}
        except ValueError:
            pass
        try:
            page = s.get(base + "/", timeout=timeout).text.lower()
        except requests.RequestException:
            page = ""
        return {"reachable": True, "kind": "huawei" if "huawei" in page else "unknown", "url": base}
    return {"reachable": False, "kind": "unknown", "url": normalise_url(host)}


_ARP = re.compile(r"^\s*(\d+\.\d+\.\d+\.\d+)\s+([0-9a-f]{2}(?:-[0-9a-f]{2}){5})\s+dynamic", re.I | re.M)


def neighbours(subnet_of: str) -> list[tuple[str, str]]:
    """(ip, mac) of devices this laptop has talked to recently on the router's /24 (Windows ARP table)."""
    out = subprocess.run(["arp", "-a"], capture_output=True, text=True, creationflags=0x08000000).stdout
    prefix = subnet_of.rsplit(".", 1)[0] + "."
    return [(ip, mac.replace("-", ":").lower()) for ip, mac in _ARP.findall(out)
            if ip.startswith(prefix) and ip != subnet_of and not mac.lower().startswith(("ff-", "01-00-5e"))]


class BasicRouter:
    """No router login. Devices come from the laptop's ARP table; router-only features say they're unavailable."""
    kind = "basic"
    caps: frozenset = frozenset()

    def __init__(self, url: str):
        self.url = normalise_url(url)
        self.host = host_of(self.url)

    def wifi_clients(self) -> dict:
        return {"clients": [{"MACAddress": mac, "IPAddress": ip, "HostName": "", "AliasName": ""}
                            for ip, mac in neighbours(self.host)], "ssids": []}

    def dhcp_leases(self) -> list[dict]:
        return []

    def mac_table(self) -> list[dict]:
        return []

    def dsl(self) -> dict:
        raise Unsupported("line readings need a supported router")

    def device_info(self) -> dict:
        return {}

    def reboot(self) -> None:
        raise Unsupported("Restarting from the app works only with the ZTE H188A. Use the router's power button.")

    def block(self, mac: str, label: str) -> None:
        raise Unsupported("Blocking from the app works only with the ZTE H188A.")

    def unblock(self, mac: str) -> None:
        raise Unsupported("Blocking from the app works only with the ZTE H188A.")

    def blocked_macs(self) -> set[str]:
        return set()


def make_router(kind: str, url: str, user: str, password: str):
    return ZteRouter(normalise_url(url), user, password) if kind == "zte" else BasicRouter(url)


_PAIR = re.compile(r"<ParaName>([^<]*)</ParaName><ParaValue>([^<]*)</ParaValue>")
_OBJ = re.compile(r"<((?:OBJ|ID)_[A-Z0-9_]+)>(.*?)</\1>", re.S)
_INST = re.compile(r"<Instance>(.*?)</Instance>", re.S)


def parse(xml: str) -> dict[str, list[dict[str, str]]]:
    """Turn the router's ParaName/ParaValue XML into {OBJ_X: [ {field: value}, ...]}."""
    if "SessionTimeout" in xml:
        raise RouterError("SessionTimeout")
    out: dict[str, list[dict[str, str]]] = {}
    for obj, body in _OBJ.findall(xml):
        rows = []
        for inst in _INST.findall(body):
            row = {}
            for k, v in _PAIR.findall(inst):
                k = k.split(".", 1)[1] if k.startswith(obj + ".") else k
                row[k] = html.unescape(v)
            rows.append(row)
        out[obj] = rows
    return out


def _session_token(page: str) -> str | None:
    m = list(re.finditer(r'_sessionTmpToken = "((?:\\x[0-9a-fA-F]{2})+)"', page))
    if not m:
        return None
    return bytes.fromhex(m[-1].group(1).replace("\\x", "")).decode()


class ZteRouter:
    kind = "zte"
    caps = frozenset({"line", "wifi", "leases", "block", "reboot"})

    def __init__(self, url: str, user: str, password: str, timeout: float = 10):
        self.url = url.rstrip("/")
        self.host = host_of(self.url)
        self.user, self.password = user, password
        self.timeout = timeout
        self.s = requests.Session()
        self.s.verify = False
        self.lock = threading.Lock()
        self.logged_in = False
        self.login_failures = 0
        self.locked_until = 0.0

    # ---------- session ----------
    def _get(self, path: str) -> str:
        r = self.s.get(self.url + path, timeout=self.timeout)
        return r.text

    def login(self) -> None:
        if time.time() < self.locked_until:
            raise LoginError("router login paused after a failed attempt")
        if not self.password:
            raise LoginError("Router login not set up yet. Enter it in Settings.")
        self.s = requests.Session()
        self.s.verify = False
        entry = self.s.get(self.url + "/?_type=loginData&_tag=login_entry", timeout=self.timeout).json()
        if entry.get("lockingTime", 0):
            self.locked_until = time.time() + int(entry["lockingTime"]) + 5
            raise LoginError(f"router is locking logins for {entry['lockingTime']}s")
        rnd = re.sub(r"<[^>]+>", "", self._get("/?_type=loginData&_tag=login_token")).strip()
        pw = hashlib.sha256((self.password + rnd).encode()).hexdigest()
        r = self.s.post(
            self.url + "/?_type=loginData&_tag=login_entry",
            data={"Password": pw, "Username": self.user, "_sessionTOKEN": entry["sess_token"], "action": "login"},
            timeout=self.timeout,
        ).json()
        if not r.get("login_need_refresh"):
            self.login_failures += 1
            # never hammer the router with a wrong password: back off hard
            self.locked_until = time.time() + 300 * self.login_failures
            raise LoginError(r.get("loginErrMsg") or "login rejected")
        self.login_failures = 0
        self.logged_in = True

    def _open_view(self, view: str) -> str:
        page = self._get(f"/?_type=menuView&_tag={view}&Menu3Location=0")
        if "SessionTimeout" in page[:3000] or "Frm_Password" in page:
            raise RouterError("SessionTimeout")
        return page

    def read(self, view: str, *tags: str) -> dict[str, dict]:
        """Open a view, then fetch and parse each of its data tags."""
        with self.lock:
            for attempt in (1, 2):
                try:
                    if not self.logged_in:
                        self.login()
                    self._open_view(view)
                    return {t: parse(self._get("/?_type=menuData&_tag=" + t)) for t in tags}
                except RouterError as e:
                    if isinstance(e, LoginError) or attempt == 2:
                        raise
                    self.logged_in = False
        raise RouterError("unreachable")

    def write(self, view: str, tag: str, fields: list[tuple[str, str]]) -> dict:
        """POST a change the way the web UI does. Returns the parsed reply."""
        with self.lock:
            if not self.logged_in:
                self.login()
            token = _session_token(self._open_view(view))  # each view carries a fresh token
            if token is None:
                self.logged_in = False
                raise RouterError("no session token")
            body = "&".join(f"{k}={urllib.parse.quote(v, safe='')}" for k, v in fields)
            body += "&_sessionTOKEN=" + token
            r = self.s.post(
                self.url + "/?_type=menuData&_tag=" + tag,
                data=body,
                headers={"Check": hashlib.sha256(body.encode()).hexdigest(),
                         "Content-Type": "application/x-www-form-urlencoded; charset=UTF-8"},
                timeout=self.timeout,
            )
            err = re.search(r"<IF_ERRORSTR>([^<]*)</IF_ERRORSTR>", r.text)
            if not err or err.group(1) != "SUCC":
                detail = re.sub(r"<[^>]+>", " ", r.text)
                raise RouterError("router refused the change: " + html.unescape(" ".join(detail.split()))[:300])
            return parse(r.text)

    # ---------- reads ----------
    def wifi_clients(self) -> list[dict]:
        d = self.read("localNetStatus", "accessdev_ssiddev_lua.lua", "accessdev_landevs_lua.lua", "wlan_status_lua.lua")
        clients = d["accessdev_ssiddev_lua.lua"].get("OBJ_ACCESSDEV_ID", [])
        wired = d["accessdev_landevs_lua.lua"].get("OBJ_ACCESSDEV_ID", [])
        for c in wired:
            c["AliasName"] = c.get("AliasName") or "LAN"
        aps = {a["Alias"]: a for a in d["wlan_status_lua.lua"].get("OBJ_WLANAP_ID", [])}
        counters = d["wlan_status_lua.lua"].get("OBJ_WLANCONFIGDRV_ID", [])
        bands = {s["_InstID"]: s["Band"] for s in d["wlan_status_lua.lua"].get("OBJ_WLANSETTING_ID", [])}
        ssids = []
        for c in counters:
            alias = "SSID" + c["_InstID"].rsplit("AP", 1)[-1]
            ap = aps.get(alias, {})
            ssids.append({
                "alias": alias, "ssid": ap.get("ESSID", ""), "enabled": ap.get("Enable") == "1",
                "band": bands.get(c.get("WLANViewName", ""), ""), "channel": c.get("ChannelInUsed"),
                "tx_bytes": int(c.get("TotalBytesSent") or 0), "rx_bytes": int(c.get("TotalBytesReceived") or 0),
            })
        return {"clients": clients + wired, "ssids": ssids}

    def dhcp_leases(self) -> list[dict]:
        d = self.read("lanMgrIpv4", "dhcp4s_dhcphostinfo_m.lua")
        return d["dhcp4s_dhcphostinfo_m.lua"].get("OBJ_DHCPHOSTINFO_ID", [])

    def mac_table(self) -> list[dict]:
        d = self.read("macTable", "macinfo_mactable_lua.lua")
        return d["macinfo_mactable_lua.lua"].get("OBJ_GETMACINST_ID", [])

    def dsl(self) -> dict:
        d = self.read("dslWanStatus", "dsl_interface_status_lua.lua", "wan_internet_lua.lua&TypeUplink=1&pageType=1")
        line = (d["dsl_interface_status_lua.lua"].get("OBJ_DSLINTERFACE_ID") or [{}])[0]
        wans = d["wan_internet_lua.lua&TypeUplink=1&pageType=1"]
        wan = next((w for rows in wans.values() for w in rows if w.get("ConnStatus") == "Connected"), {})
        return {"line": line, "wan_connected": bool(wan), "wan_uptime": int(wan.get("UpTime") or 0),
                "wan_type": wan.get("TransType", ""), "wan": wan}

    def device_info(self) -> dict:
        d = self.read("statusMgr", "devmgr_statusmgr_lua.lua")
        return (d["devmgr_statusmgr_lua.lua"].get("OBJ_DEVINFO_ID") or [{}])[0]

    # ---------- reboot ----------
    def reboot(self) -> None:
        """Restart the router (Management > Device Management > Reboot). NOT the factory reset next to it."""
        try:
            self.write("rebootAndReset", "devmgr_restartmgr_lua.lua", [("IF_ACTION", "Restart")])
        except requests.RequestException:
            pass  # the router may drop the connection as it goes down: that is success
        finally:
            self.logged_in = False

    # ---------- blocking (firewall MAC filter, "Black List" mode) ----------
    BLOCK_PREFIX = "WM-"

    def mac_filter(self) -> dict:
        d = self.read("filterCriteria", "firewall_filterglobal_m.lua", "firewall_macfilter_m.lua")
        base = (d["firewall_filterglobal_m.lua"].get("OBJ_FWBASE_ID") or [{}])[0]
        rules = d["firewall_macfilter_m.lua"].get("OBJ_MACFILTER_ID", [])
        return {"enabled": base.get("MacFilterEnable") == "1", "mode": base.get("MacFilterTarget"), "rules": rules}

    def block(self, mac: str, label: str) -> None:
        mac = mac.lower()
        state = self.mac_filter()
        if state["mode"] != "Discard":
            # In White List mode an enabled filter would cut off every device not listed.
            raise RouterError("router MAC filter is in White List mode; refusing to change it")
        if any(r.get("SrcMacAddr", "").lower() == mac for r in state["rules"]):
            pass
        else:
            name = (self.BLOCK_PREFIX + re.sub(r"[^A-Za-z0-9]", "", label))[:10]
            self.write("filterCriteria", "firewall_macfilter_m.lua", [
                ("IF_ACTION", "Apply"), ("OBJ_MACFILTER_ID._OBJ_InstID", "-1"),
                ("OBJ_MACFILTER_ID.Name", name), ("OBJ_MACFILTER_ID.Type", "Route"),
                ("OBJ_MACFILTER_ID.Protocol", "ALL"), ("OBJ_MACFILTER_ID.SrcMacAddr", mac),
            ])
        if not state["enabled"]:
            self.write("filterCriteria", "firewall_filterglobal_m.lua", [
                ("IF_ACTION", "Apply"), ("OBJ_FWBASE_ID._OBJ_InstID", "IGD"),
                ("OBJ_FWBASE_ID.MacFilterEnable", "1"), ("OBJ_FWBASE_ID.MacFilterTarget", "Discard"),
            ])

    def unblock(self, mac: str) -> None:
        mac = mac.lower()
        for r in self.mac_filter()["rules"]:
            if r.get("SrcMacAddr", "").lower() == mac:
                self.write("filterCriteria", "firewall_macfilter_m.lua", [
                    ("IF_ACTION", "Delete"), ("OBJ_MACFILTER_ID._OBJ_InstID", r["_OBJ_InstID"]),
                ])

    def blocked_macs(self) -> set[str]:
        st = self.mac_filter()
        if not st["enabled"] or st["mode"] != "Discard":
            return set()
        return {r.get("SrcMacAddr", "").lower() for r in st["rules"]}
