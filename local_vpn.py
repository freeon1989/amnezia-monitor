# -*- coding: utf-8 -*-
"""Локальный VPN на этом компьютере: интерфейс и страна выхода.

Интерфейс определяется без сети (sysfs, ipconfig, ifconfig). Страна — короткий
HTTPS GeoIP в фоновом потоке, с кэшем. Пароли и ключи сюда не попадают.
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Callable, Optional

import theme

EXIT_URLS = (
    "https://ipwho.is/",
    "https://ipapi.co/json/",
    "https://get.geojs.io/v1/ip/geo.json",
)
EXIT_TTL = 90.0
TIMEOUT = 5

_STRONG = re.compile(
    r"amnezia|wireguard|openvpn|wintun|nordlynx|mullvad|"
    r"(?:^|[^a-z0-9])(?:awg|amn|tun|tap|wg)\d*(?:[^a-z0-9]|$)",
    re.I,
)
_SOFT = re.compile(r"^(utun\d*|ppp\d*|ipsec\d*)$", re.I)
_SKIP = re.compile(
    r"^(lo|docker\d*|br-\w+|veth\w*|virbr\d*|vmnet\d*|vboxnet\d*|"
    r"eth\d*|en\d*|wlan\d*|wl\d*|wifi\d*|lan\d*)$",
    re.I,
)


def is_vpn_name(name: str) -> bool:
    n = (name or "").strip()
    if not n:
        return False
    last = n.split()[-1]
    if _SKIP.match(last) or _SKIP.match(n):
        return False
    return bool(_STRONG.search(n))


def is_soft_vpn(name: str) -> bool:
    return bool(_SOFT.match((name or "").strip()))


def _ipv4(text: str):
    try:
        import ipaddress
        return ipaddress.ip_address(text)
    except ValueError:
        return None


def has_tunnel_addr(addresses) -> bool:
    import ipaddress
    nets = (
        ipaddress.ip_network("10.0.0.0/8"),
        ipaddress.ip_network("172.16.0.0/12"),
        ipaddress.ip_network("100.64.0.0/10"),
    )
    for raw in addresses or []:
        ip = _ipv4(str(raw))
        if ip is None or ip.version != 4:
            continue
        if any(ip in net for net in nets):
            return True
    return False


def detect_active(ifaces, default_ifaces=()) -> dict:
    """Активный VPN: поднятый tun/wg/amnezia/… или utun с адресом туннеля / маршрутом по умолчанию."""
    defaults = [str(x) for x in (default_ifaces or []) if x]
    chosen = None
    via = False
    for iface in ifaces or []:
        name = str(iface.get("name") or "")
        if not iface.get("up"):
            continue
        addrs = [str(a) for a in (iface.get("addresses") or [])]
        strong = is_vpn_name(name)
        soft = is_soft_vpn(name) and (name in defaults or has_tunnel_addr(addrs))
        if not strong and not soft:
            continue
        item = {"name": name, "addresses": addrs, "via": name in defaults}
        if chosen is None or item["via"]:
            chosen = item
            via = item["via"]
    if chosen is None:
        for name in defaults:
            if is_vpn_name(name) or is_soft_vpn(name):
                return {"active": True, "iface": name, "addresses": [], "via_route": True}
        return {"active": False, "iface": "", "addresses": [], "via_route": False}
    return {"active": True, "iface": chosen["name"], "addresses": chosen["addresses"], "via_route": via}


def iface_up(operstate: str, flags_hex: str) -> bool:
    oper = (operstate or "").strip().lower()
    if oper == "down":
        return False
    if oper == "up":
        return True
    try:
        return int((flags_hex or "").strip() or "0", 16) & 1 == 1
    except ValueError:
        return False


def parse_proc_route(text: str) -> list:
    out = []
    for i, line in enumerate((text or "").splitlines()):
        parts = line.split()
        if len(parts) < 2:
            continue
        if i == 0 and parts[0].lower() == "iface":
            continue
        if parts[1] == "00000000":
            out.append(parts[0])
    return out


def parse_ip_addr(text: str) -> dict:
    out = {}
    for line in (text or "").splitlines():
        m = re.search(r"^\d+:\s+(\S+)\s+inet\s+(\d+\.\d+\.\d+\.\d+)", line)
        if not m:
            continue
        out.setdefault(m.group(1).rstrip(":"), []).append(m.group(2))
    return out


def parse_ipconfig(text: str) -> list:
    ifaces = []
    name = None
    addrs = []
    disconnected = False

    def flush():
        nonlocal name, addrs, disconnected
        if name:
            up = bool(addrs) and not disconnected
            ifaces.append({"name": name, "up": up, "addresses": list(addrs)})
        name, addrs, disconnected = None, [], False

    for line in (text or "").splitlines():
        if line and not line[:1].isspace() and line.rstrip().endswith(":"):
            flush()
            name = line.rstrip()[:-1].strip()
            continue
        if name is None:
            continue
        low = line.lower()
        if "disconnected" in low or "отключ" in low:
            disconnected = True
        if not any(k in low for k in ("ipv4", "ip address", "ip-адрес", "ipv4-адрес")):
            continue
        m = re.search(r"(\d{1,3}(?:\.\d{1,3}){3})", line)
        if not m:
            continue
        ip = m.group(1)
        if ip.startswith("169.254."):
            continue
        addrs.append(ip)
    flush()
    return ifaces


def parse_ifconfig(text: str) -> list:
    ifaces = []
    name = None
    up = False
    addrs = []

    def flush():
        nonlocal name, up, addrs
        if name:
            ifaces.append({"name": name, "up": up, "addresses": list(addrs)})
        name, up, addrs = None, False, []

    for line in (text or "").splitlines():
        if line and not line[:1].isspace():
            flush()
            m = re.match(r"^([^:\s]+):\s+flags=\d+<([^>]*)>", line)
            if not m:
                continue
            name = m.group(1)
            up = "UP" in m.group(2).split(",")
            continue
        if name is None:
            continue
        m = re.search(r"\binet\s+(\d+\.\d+\.\d+\.\d+)", line)
        if m and not m.group(1).startswith("169.254."):
            addrs.append(m.group(1))
    flush()
    return ifaces


def parse_route_get(text: str) -> list:
    out = []
    for line in (text or "").splitlines():
        m = re.search(r"interface:\s*(\S+)", line)
        if m:
            out.append(m.group(1))
    return out


def collect_linux(net_root, route_text: str, addr_text: str = "") -> dict:
    root = Path(net_root)
    ifaces = []
    if root.is_dir():
        for p in sorted(root.iterdir()):
            if not p.exists():
                continue
            oper = _read_text(p / "operstate")
            flags = _read_text(p / "flags")
            ifaces.append({"name": p.name, "up": iface_up(oper, flags), "addresses": []})
    by_addr = parse_ip_addr(addr_text)
    for iface in ifaces:
        iface["addresses"] = by_addr.get(iface["name"], [])
    return detect_active(ifaces, parse_proc_route(route_text))


def flag_emoji(code: str) -> str:
    cc = (code or "").strip().upper()
    if len(cc) != 2 or not cc.isalpha():
        return ""
    return "".join(chr(0x1F1E6 + ord(ch) - 65) for ch in cc)


def russian_name(code: str, english: str = "") -> str:
    cc = (code or "").strip().lower()
    if not re.fullmatch(r"[a-z]{2}", cc):
        return (english or "").strip()
    known = theme.country_name(cc)
    if known and known.upper() != cc.upper():
        return known
    en = (english or "").strip()
    if en and len(en) != 2:
        return en
    return cc.upper()


def flag_url(code: str) -> Optional[str]:
    cc = (code or "").strip().lower()
    if not re.fullmatch(r"[a-z]{2}", cc):
        return None
    if (theme.ASSETS_DIR / "flags" / f"{cc}.svg").is_file():
        return f"/theme/flags/{cc}.svg"
    return None


def parse_exit(data, now: float) -> Optional[dict]:
    if not isinstance(data, dict):
        return None
    if data.get("success") is False or data.get("error") is True:
        return None
    ip = str(data.get("ip") or "").strip()
    if not ip:
        return None
    code = str(data.get("country_code") or "").strip()
    if len(code) != 2:
        country = str(data.get("country") or "").strip()
        if len(country) == 2:
            code = country
    if not re.fullmatch(r"[A-Za-z]{2}", code or ""):
        return None
    code = code.upper()
    english = str(data.get("country_name") or "").strip()
    if not english:
        raw = str(data.get("country") or "").strip()
        if len(raw) != 2:
            english = raw
    city = str(data.get("city") or "").strip()
    return {
        "ip": ip,
        "country_code": code,
        "country": russian_name(code, english),
        "country_en": english,
        "city": city,
        "flag": flag_emoji(code),
        "flag_url": flag_url(code),
        # тема страны выхода (фон и героиня), как у сервера с этой страной
        "theme": theme.theme_for("", manual=code.lower()),
        "at": now,
    }


def lookup_exit(fetch: Callable, now: float) -> Optional[dict]:
    for url in EXIT_URLS:
        if not str(url).startswith("https://"):
            continue
        try:
            raw = fetch(url)
            if isinstance(raw, (bytes, str)):
                data = json.loads(raw)
            else:
                data = raw
            parsed = parse_exit(data, now)
            if parsed:
                return parsed
        except Exception:
            continue
    return None


def _read_text(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""


def _decode(raw: bytes) -> str:
    if sys.platform.startswith("win"):
        try:
            return raw.decode("mbcs")
        except Exception:
            pass
    return raw.decode("utf-8", "replace")


def _run(args, timeout=2) -> str:
    try:
        flags = getattr(subprocess, "CREATE_NO_WINDOW", 0)
        proc = subprocess.run(args, capture_output=True, timeout=timeout, check=False, creationflags=flags)
        return _decode(proc.stdout or b"")
    except Exception:
        return ""


def collect_state() -> dict:
    if sys.platform.startswith("win"):
        return detect_active(parse_ipconfig(_run(["ipconfig", "/all"], timeout=3)))
    if sys.platform == "darwin":
        ifaces = parse_ifconfig(_run(["ifconfig"], timeout=3))
        return detect_active(ifaces, parse_route_get(_run(["route", "-n", "get", "default"], timeout=2)))
    route = _read_text(Path("/proc/net/route"))
    return collect_linux("/sys/class/net", route, _run(["ip", "-o", "-4", "addr"], timeout=2))


def http_fetch(url: str, timeout: int = TIMEOUT):
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "AmneziaMonitor"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.load(resp)


class Watch:
    """Снимок отдаётся сразу. Сеть — только в фоне и не чаще TTL, пока туннель тот же."""

    def __init__(self, collect: Optional[Callable] = None, fetch: Optional[Callable] = None,
                 now: Optional[Callable] = None, ttl: float = EXIT_TTL):
        self.collect = collect or collect_state
        self.fetch = fetch or http_fetch
        self.now = now or time.time
        self.ttl = ttl
        self._lock = threading.Lock()
        self._active = False
        self._iface = ""
        self._addresses = []
        self._key = ""
        self._country = None
        self._error = None
        self._at = 0.0
        self._pending = False
        self._force = False
        self._thread = None

    def snapshot(self, kick: bool = True) -> dict:
        with self._lock:
            if kick:
                self._kick()
            return self._public()

    def poke(self, force: bool = False) -> None:
        with self._lock:
            if force:
                self._force = True
            self._kick()

    def refresh_now(self) -> None:
        self._refresh()

    def wait(self, timeout: float = 3) -> bool:
        with self._lock:
            thread = self._thread
        if thread is not None:
            thread.join(timeout)
        return thread is None or not thread.is_alive()

    def _kick(self) -> None:
        thread = self._thread
        if thread is not None and thread.is_alive():
            return
        self._pending = True
        self._thread = threading.Thread(target=self._thread_main, daemon=True)
        self._thread.start()

    def _thread_main(self) -> None:
        try:
            self._refresh()
        finally:
            with self._lock:
                self._pending = False
                if self._force:
                    self._kick()

    def _refresh(self) -> None:
        try:
            found = self.collect() or {}
        except Exception:
            found = {}
        if not isinstance(found, dict):
            found = {}
        active = bool(found.get("active"))
        iface = str(found.get("iface") or "") if active else ""
        addrs = [str(a) for a in (found.get("addresses") or [])] if active else []
        key = (iface + "|" + ",".join(addrs)) if active else ""
        now = float(self.now())
        with self._lock:
            force = self._force
            self._force = False
            self._active = active
            self._iface = iface
            self._addresses = addrs
            if not active:
                self._key = ""
                self._country = None
                self._error = None
                self._at = now
                return
            key_changed = key != self._key
            if key_changed:
                self._country = None
                self._error = None
                self._key = key
            fresh = (not key_changed) and self._country is not None and (now - self._at) < self.ttl and not force
            if fresh:
                self._error = None
                return
        looked = None
        try:
            looked = lookup_exit(self.fetch, now)
        except Exception:
            looked = None
        with self._lock:
            if not self._active or self._key != key:
                return
            if looked is None:
                if self._country is None:
                    self._error = "не удалось узнать страну"
                return
            self._country = looked
            self._error = None
            self._at = now
            self._key = key

    def _public(self) -> dict:
        country = dict(self._country) if isinstance(self._country, dict) and self._active else None
        return {
            "active": self._active,
            "iface": self._iface if self._active else "",
            "country": country,
            "error": self._error if self._active and country is None else None,
            "pending": bool(self._pending and self._active and country is None),
        }


_shared = None
_shared_lock = threading.Lock()


def shared() -> Watch:
    global _shared
    with _shared_lock:
        if _shared is None:
            _shared = Watch()
        return _shared
