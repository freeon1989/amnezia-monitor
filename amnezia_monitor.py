#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
amnezia_monitor — агент мониторинга собственных серверов AmneziaVPN (только чтение).

Команды:
  check    — один проход опроса всех серверов
  run      — бесконечный цикл с интервалом из конфига
  summary  — сводка по истории (SQLite); --hours N, --send — отправить в Telegram
Режим --demo — работа на встроенных тестовых данных, без реальных серверов.

На серверах выполняются ТОЛЬКО команды чтения (см. READ_ONLY_COMMANDS).
Пароли и ключи никогда не пишутся в лог и в базу.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import logging
import os
import re
import shlex
import socket
import sqlite3
import subprocess
import sys
import threading
import time
from dataclasses import dataclass, field
from datetime import datetime
from pathlib import Path
from typing import Callable, Optional

try:
    import yaml
except ImportError:  # pragma: no cover
    yaml = None

log = logging.getLogger("amnezia_monitor")

ONLINE_HANDSHAKE_SEC = 180
DEFAULT_INTERVAL = 60
WG_TYPES = ("awg", "wireguard")
KNOWN_PREFIX = "amnezia"

# ---------------------------------------------------------------------------
# Конфиг
# ---------------------------------------------------------------------------

class ConfigError(Exception):
    pass


@dataclass
class ServerCfg:
    name: str
    host: str
    port: int = 22
    user: str = "root"
    key_path: Optional[str] = None
    password: Optional[str] = field(default=None, repr=False)   # не попадает в repr/лог
    docker_cmd: str = "docker"
    timeout: int = 20
    notes: str = ""
    block_ports: list = field(default_factory=list)   # [(port, "tcp"|"tls"|"udp")] — доп. порты для проверки блокировок
    block_sni: Optional[str] = None                   # SNI для TLS-проверки портов Xray/Reality
    country: str = ""                                 # код страны для оформления панели ("" = автоматически)

    def safe(self) -> str:
        auth = "key" if self.key_path else ("password" if self.password else "agent")
        return f"{self.name} ({self.user}@{self.host}:{self.port}, auth={auth})"


@dataclass
class Config:
    servers: list
    interval: int = DEFAULT_INTERVAL
    db_path: str = "amnezia_monitor.db"
    telegram_token: Optional[str] = field(default=None, repr=False)
    telegram_chat_id: Optional[str] = None
    cpu_threshold: float = 85.0
    mem_threshold: float = 90.0
    handshake_online_sec: int = ONLINE_HANDSHAKE_SEC
    clients: dict = field(default_factory=dict)        # pubkey -> имя
    daily_summary_hour: Optional[int] = None           # час локального времени, напр. 9
    block_check_enabled: bool = True                   # фоновая проверка блокировок
    block_check_hours: float = 6.0                     # период фоновой проверки, часов
    animations: bool = True                            # анимации панели (appearance.animations)
    geoip: bool = False                                # страна сервера по IP через ip-api.com (appearance.geoip)
    theme_override: str = ""                           # ручная героиня; пусто = авто по серверу / VPN
    cascade: object = None                             # cascade.CascadeCfg; по умолчанию выключен
    ru_watch: bool = False                             # снимки conntrack: только после кнопки, по умолчанию выключено
    ru_risk_pct: float = 20.0                          # доля РФ-трафика, после которой пишем предупреждение


_PORT_ITEM_RE = re.compile(r"^(\d{1,5})(?:/(tcp|udp|tls))?$", re.I)


def _theme_override(raw: dict) -> str:
    """Код закреплённой героини. Битый код в yaml не роняет загрузку конфига."""
    import theme
    try:
        return theme.normalize_theme_override((raw.get("appearance") or {}).get("theme_override"))
    except ValueError:
        return ""


def _risk_pct(value) -> float:
    try:
        pct = float(value)
    except (TypeError, ValueError):
        return 20.0
    return min(100.0, max(1.0, pct))


def parse_port_list(value) -> list:
    """'443/tls, 51820/udp, 8443' -> [(443, 'tls'), (51820, 'udp'), (8443, 'tcp')]. Ошибка -> ValueError.
    tls — TCP-порт с TLS (Xray/Reality): проверяется рукопожатием TLS, а не только подключением."""
    if value is None or value == "":
        return []
    items = value if isinstance(value, (list, tuple)) else re.split(r"[,;\s]+", str(value))
    out = []
    for it in items:
        it = str(it).strip()
        if not it:
            continue
        m = _PORT_ITEM_RE.match(it)
        if not m or not 1 <= int(m.group(1)) <= 65535:
            raise ValueError(f"неверный порт: {it!r} (пример: 443/tls, 8080/tcp, 51820/udp)")
        pair = (int(m.group(1)), (m.group(2) or "tcp").lower())
        if pair not in out:
            out.append(pair)
    return out


def load_dotenv(path: Path) -> None:
    """Простейший загрузчик .env (KEY=VALUE), не перезаписывает уже заданные переменные."""
    if not path.is_file():
        return
    for line in path.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k.startswith("export "):
            k = k[7:].strip()
        v = v.strip().strip('"').strip("'")
        os.environ.setdefault(k, v)


def _tg_token(tg: dict) -> Optional[str]:
    if tg.get("token_enc"):
        import secrets_store
        try:
            return secrets_store.unprotect(str(tg["token_enc"]))
        except Exception:
            log.error("Не удалось расшифровать токен Telegram — задайте его заново")
            return None
    if tg.get("token"):
        return str(tg["token"])
    return os.environ.get(tg.get("token_env", "TELEGRAM_BOT_TOKEN"))


def _country_code(value) -> str:
    v = str(value or "").strip().lower()
    return v if re.match(r"^[a-z]{2}$", v) else ""



def _load_cascade(raw: dict, names: list):
    """Секция cascade необязательна. Битые ссылки отбрасываются, панель не падает."""
    import cascade
    try:
        return cascade.parse_cascade(raw, names, strict=False)
    except Exception as e:
        log.warning("Секция cascade пропущена: %s", e)
        return cascade.empty()


def load_config(path: str, allow_empty: bool = False) -> Config:
    if yaml is None:
        raise ConfigError("Не установлен PyYAML: pip install -r requirements.txt")
    p = Path(path)
    if not p.is_file():
        raise ConfigError(f"Файл конфигурации не найден: {path}")
    load_dotenv(p.parent / ".env")
    raw = yaml.safe_load(p.read_text(encoding="utf-8")) or {}
    defaults = raw.get("defaults") or {}
    for forbidden in ("password", "password_env", "password_enc"):
        if forbidden in defaults:
            raise ConfigError("Пароль нельзя задавать в defaults: у каждого сервера должен быть свой "
                              "password или password_env")
    servers, names, pw_seen = [], set(), {}
    for i, s in enumerate(raw.get("servers") or []):
        s = {**defaults, **(s or {})}
        name, host = s.get("name"), s.get("host")
        if not name or not host:
            raise ConfigError(f"servers[{i}]: обязательны поля name и host")
        if name in names:
            raise ConfigError(f"Повтор имени сервера: {name}")
        names.add(name)
        password = s.get("password")
        if s.get("password_enc"):          # зашифровано приложением (DPAPI на Windows)
            import secrets_store
            try:
                password = secrets_store.unprotect(str(s["password_enc"]))
            except Exception:
                raise ConfigError(f"{name}: не удалось расшифровать пароль (файл создан другим пользователем "
                                  f"Windows?) — задайте пароль заново в настройках")
        if s.get("password_env"):
            password = os.environ.get(str(s["password_env"]))
            if not password:
                raise ConfigError(f"{name}: переменная окружения {s['password_env']} не задана")
        key_path = s.get("key_path")
        if key_path:
            key_path = os.path.expanduser(str(key_path))
        if password is not None:
            password = str(password)
            if password in pw_seen:
                log.warning("Серверы %s и %s используют одинаковый пароль — рекомендуем разные",
                            pw_seen[password], name)
            pw_seen.setdefault(password, name)
        try:
            block_ports = parse_port_list(s.get("block_ports"))
        except ValueError as e:
            raise ConfigError(f"{name}: block_ports — {e}")
        servers.append(ServerCfg(
            name=str(name), host=str(host), port=int(s.get("port", 22)),
            user=str(s.get("user", "root")), key_path=key_path, password=password,
            docker_cmd=str(s.get("docker_cmd", "docker")), timeout=int(s.get("timeout", 20)),
            notes=str(s.get("notes") or ""), block_ports=block_ports,
            block_sni=(str(s["block_sni"]).strip() or None) if s.get("block_sni") else None,
            country=_country_code(s.get("country")),
        ))
    if not servers and not allow_empty:
        raise ConfigError("В конфиге нет ни одного сервера (секция servers)")
    tg = raw.get("telegram") or {}
    th = raw.get("thresholds") or {}
    bc = raw.get("block_check") or {}
    try:
        bc_hours = float(bc.get("interval_hours", 6))
    except (TypeError, ValueError):
        raise ConfigError("block_check.interval_hours должен быть числом")
    return Config(
        servers=servers,
        interval=int(raw.get("interval", DEFAULT_INTERVAL)),
        db_path=str(raw.get("db_path", p.parent / "amnezia_monitor.db")),
        telegram_token=_tg_token(tg),
        telegram_chat_id=(str(tg["chat_id"]) if tg.get("chat_id") else None)
        or os.environ.get(tg.get("chat_id_env", "TELEGRAM_CHAT_ID")),
        cpu_threshold=float(th.get("cpu_percent", 85)),
        mem_threshold=float(th.get("mem_percent", 90)),
        handshake_online_sec=int(th.get("handshake_online_sec", ONLINE_HANDSHAKE_SEC)),
        clients={str(k): str(v) for k, v in (raw.get("clients") or {}).items()},
        daily_summary_hour=raw.get("daily_summary_hour"),
        block_check_enabled=bool(bc.get("enabled", True)),
        block_check_hours=min(168.0, max(1.0, bc_hours)),
        animations=bool((raw.get("appearance") or {}).get("animations", True)),
        geoip=bool((raw.get("appearance") or {}).get("geoip", False)),
        theme_override=_theme_override(raw),
        cascade=_load_cascade(raw, [s.name for s in servers]),
        ru_watch=bool((raw.get("ru_watch") or {}).get("enabled", False)),
        ru_risk_pct=_risk_pct(raw.get("ru_risk_pct", 20)),
    )

# ---------------------------------------------------------------------------
# Парсеры (чистые функции — покрыты тестами)
# ---------------------------------------------------------------------------

def parse_uptime_seconds(text: str) -> Optional[float]:
    try:
        return float(text.split()[0])
    except (ValueError, IndexError):
        return None


def parse_loadavg(text: str) -> Optional[tuple]:
    try:
        a = text.split()
        return float(a[0]), float(a[1]), float(a[2])
    except (ValueError, IndexError):
        return None


def parse_meminfo(text: str) -> dict:
    vals = {}
    for line in text.splitlines():
        m = re.match(r"(\w+):\s+(\d+)", line)
        if m:
            vals[m.group(1)] = int(m.group(2)) * 1024
    total = vals.get("MemTotal")
    avail = vals.get("MemAvailable", vals.get("MemFree"))
    if not total or avail is None:
        return {}
    used = total - avail
    return {"total": total, "used": used, "percent": round(used * 100.0 / total, 1)}


def _cpu_line(line: str) -> Optional[tuple]:
    """(busy, total) из одной строки 'cpu  user nice system idle iowait irq softirq steal guest guest_nice'.
    guest/guest_nice уже входят в user/nice, поэтому берутся первые 8 полей (steal — тоже занято:
    это время, которое отнял гипервизор). Старые ядра дают только 4 поля — это тоже годится."""
    parts = line.split()
    if not parts or parts[0] != "cpu":
        return None
    try:
        nums = [int(x) for x in parts[1:9]]
    except ValueError:
        return None
    if len(nums) < 4:
        return None
    idle = nums[3] + (nums[4] if len(nums) > 4 else 0)
    total = sum(nums)
    return total - idle, total


def parse_proc_stat_samples(text: str) -> list:
    """Все строки суммарного 'cpu ' из вывода (команда читает /proc/stat дважды с паузой 1 с)."""
    out = []
    for line in text.splitlines():
        v = _cpu_line(line.strip())
        if v is not None:
            out.append(v)
    return out


def parse_proc_stat(text: str) -> Optional[tuple]:
    """Возвращает (busy, total) jiffies из последней строки 'cpu ' в /proc/stat."""
    samples = parse_proc_stat_samples(text)
    return samples[-1] if samples else None


def cpu_from_samples(text: str) -> Optional[float]:
    """Загрузка CPU за паузу между двумя чтениями /proc/stat внутри одной команды. None — замер не вышел."""
    samples = parse_proc_stat_samples(text)
    if len(samples) < 2:
        return None
    return cpu_percent(samples[0], samples[-1])


def cpu_percent(prev: Optional[tuple], cur: Optional[tuple]) -> Optional[float]:
    if not prev or not cur:
        return None
    dt = cur[1] - prev[1]
    if dt <= 0:
        return None
    return round(max(0.0, min(100.0, (cur[0] - prev[0]) * 100.0 / dt)), 1)


def parse_net_dev(text: str) -> dict:
    """iface -> (rx_bytes, tx_bytes); lo и docker-мосты veth* пропускаются."""
    res = {}
    for line in text.splitlines():
        if ":" not in line:
            continue
        iface, data = line.split(":", 1)
        iface = iface.strip()
        if iface == "lo" or iface.startswith("veth"):
            continue
        f = data.split()
        if len(f) >= 9:
            res[iface] = (int(f[0]), int(f[8]))
    return res


def net_rates(prev: Optional[dict], cur: dict, dt: float) -> tuple:
    """Суммарные rx/tx байт/с по всем внешним интерфейсам между двумя опросами."""
    if not prev or dt <= 0:
        return None, None
    rx = tx = 0
    for iface, (r, t) in cur.items():
        if iface in prev:
            pr, pt = prev[iface]
            rx += max(0, r - pr)   # сброс счётчиков (перезагрузка) -> 0
            tx += max(0, t - pt)
    return rx / dt, tx / dt


def parse_docker_ps(text: str) -> list:
    """Строки формата '{{.Names}}|{{.Status}}|{{.Image}}[|{{.Ports}}]' -> список контейнеров Amnezia."""
    out = []
    for line in text.splitlines():
        parts = line.strip().split("|")
        if len(parts) < 2 or not parts[0]:
            continue
        name, status = parts[0], parts[1]
        image = parts[2] if len(parts) > 2 else ""
        if not (name.startswith(KNOWN_PREFIX) or "amnezia" in image):
            continue
        out.append({"name": name, "status": status, "up": status.lower().startswith("up"),
                    "type": container_type(name)})
    return out


_PUBLISHED_RE = re.compile(r"(?:^|[\s,])(?:\d{1,3}(?:\.\d{1,3}){3}|\[?[0-9a-fA-F:]*\]?):(\d{1,5})->\d{1,5}/(tcp|udp)")


def parse_published_ports(text: str) -> list:
    """Опубликованные порты работающих VPN-контейнеров из `docker ps` (4-е поле {{.Ports}}).
    Берутся контейнеры с понятным типом (awg, xray, openvpn …), в том числе не Amnezia (cascade-xray).
    Диапазоны портов пропускаются. -> [{"container", "type", "port", "proto"}]"""
    out, seen = [], set()
    for line in text.splitlines():
        parts = line.strip().split("|")
        if len(parts) < 4 or not parts[0] or not parts[1].lower().startswith("up"):
            continue
        ctype = container_type(parts[0])
        if ctype in ("other", "dns", "sftp"):
            continue
        for m in _PUBLISHED_RE.finditer(" " + parts[3]):
            key = (int(m.group(1)), m.group(2))
            if key in seen:
                continue
            seen.add(key)
            out.append({"container": parts[0], "type": ctype, "port": key[0], "proto": key[1]})
    return out


def parse_wg_listen_ports(text: str) -> list:
    """listen-port из строк интерфейса `awg/wg show all dump`. Приватный ключ (2-е поле) не читается."""
    ports = []
    for line in text.splitlines():
        f = line.rstrip("\n").split("\t")
        if len(f) < 5 or len(f) == 9:
            continue
        if f[3].isdigit() and 0 < int(f[3]) <= 65535 and int(f[3]) not in ports:
            ports.append(int(f[3]))
    return ports


def container_type(name: str) -> str:
    n = name.lower()
    for t in ("awg", "wireguard", "xray", "openvpn", "cloak", "shadowsocks", "ipsec", "dns", "sftp", "tor"):
        if t in n:
            return t
    return "other"


def parse_wg_dump(text: str, now: float, online_sec: int = ONLINE_HANDSHAKE_SEC) -> list:
    """Разбор `awg/wg show all dump`.
    Строка интерфейса (5 полей): iface, private-key, public-key, listen-port, fwmark — ПРИВАТНЫЙ
    КЛЮЧ ИГНОРИРУЕТСЯ И НИГДЕ НЕ СОХРАНЯЕТСЯ.
    Строка пира (9 полей): iface, public-key, preshared-key, endpoint, allowed-ips,
    latest-handshake, rx, tx, persistent-keepalive.
    AmneziaWG может добавлять поля обфускации в строку интерфейса — поэтому пиры
    распознаются по числу полей == 9 и числовым handshake/rx/tx."""
    peers = []
    for line in text.splitlines():
        f = line.rstrip("\n").split("\t")
        if len(f) != 9:
            continue
        try:
            hs, rx, tx = int(f[5]), int(f[6]), int(f[7])
        except ValueError:
            continue
        age = (now - hs) if hs > 0 else None
        peers.append({
            "iface": f[0], "pubkey": f[1],
            "endpoint": None if f[3] in ("(none)", "") else f[3],
            "allowed_ips": f[4], "handshake": hs, "handshake_age": age,
            "rx": rx, "tx": tx,
            "online": age is not None and age < online_sec,
        })
    return peers


_AWG_SHOW_RE = re.compile(r"^\s*(jc|jmin|jmax|s[1-4]|h[1-4])\s*:\s*(\S+)\s*$", re.I)
_AWG_CONF_RE = re.compile(r"^\s*(jc|jmin|jmax|s[1-4]|h[1-4])\s*=\s*(\S+)\s*$", re.I)
_AWG_SPLIT = "AMNEZIA_AWG_SPLIT"
# Заголовки обычного WireGuard: handshake init/response, cookie, transport.
_WG_HEADER = {1: "1", 2: "2", 3: "3", 4: "4"}


def _awg_int(value):
    if value is None:
        return None
    s = str(value).strip()
    return int(s) if s.isdigit() else None


def _header_is_default(value, n: int) -> bool:
    if value is None:
        return False
    s = str(value).strip()
    return s == str(n) or s == "%d-%d" % (n, n)


def _take_awg_fields(fields: list) -> dict:
    """Достаёт только Jc/Jmin/Jmax, S1–S4 и H1–H4. Приватный ключ и ключ защиты заголовка не читаются."""
    if len(fields) < 14:
        return {}
    fw = fields[4]
    old = fw == "off" or str(fw).startswith("0x")
    if old:
        chunk = fields[5:14]
        if len(chunk) < 9:
            return {}
        keys = ("jc", "jmin", "jmax", "s1", "s2", "h1", "h2", "h3", "h4")
    else:
        if len(fields) < 15:
            return {}
        chunk = fields[4:15]
        keys = ("jc", "jmin", "jmax", "s1", "s2", "s3", "s4", "h1", "h2", "h3", "h4")
    out = {}
    for key, raw in zip(keys, chunk):
        raw = str(raw).strip()
        if not raw or raw in ("(null)", "(none)"):
            continue
        if key.startswith("h"):
            out[key] = raw
        else:
            num = _awg_int(raw)
            if num is not None:
                out[key] = num
    if not old and len(fields) > 20:
        key = str(fields[20]).strip()
        if key and key.lower() not in ("(null)", "(none)", "off"):
            out["_header_protection"] = True
        if len(fields) > 27 and str(fields[27]).strip().lower() == "on":
            out["_random_trailers"] = True
        if len(fields) > 28 and str(fields[28]).strip().lower() == "on":
            out["_disable_cookies"] = True
    return out


def parse_awg_dump_params(text: str) -> dict:
    """Параметры обфускации из строки интерфейса `awg show all dump`.

    Старый dump: после fwmark идут Jc, Jmin, Jmax, S1, S2, H1–H4.
    Новый dump: Jc…H4 сразу после порта, fwmark в конце. Пиры (9 полей) пропускаются.
    """
    found = {}
    for line in (text or "").splitlines():
        f = line.rstrip("\n").split("\t")
        if len(f) < 5 or len(f) == 9 or not str(f[3]).isdigit():
            continue
        params = _take_awg_fields(f)
        if params:
            found = params
    return found


def parse_awg_show(text: str) -> dict:
    """Подписи `awg show`: jc, s1, h1…. Строки private key / preshared key / header protection key игнорируются.

    Текущий awg show не печатает H1–H4, если они равны 1–4, и не печатает Jc, если он 0.
    """
    params = {}
    saw_iface = False
    for line in (text or "").splitlines():
        low = line.strip().lower()
        if low.startswith("interface:"):
            saw_iface = True
            continue
        if any(k in low for k in ("private key", "preshared key", "public key")):
            continue
        if "header protection" in low:
            val = line.split(":", 1)[-1].strip() if ":" in line else ""
            if val and val.lower() not in ("(none)", "(null)", "off"):
                params["_header_protection"] = True
            continue
        if low.startswith("random trailers:") and low.endswith("on"):
            params["_random_trailers"] = True
            continue
        if "disable cookies:" in low and low.endswith("on"):
            params["_disable_cookies"] = True
            continue
        m = _AWG_SHOW_RE.match(line)
        if not m:
            continue
        key = m.group(1).lower()
        raw = m.group(2)
        if key.startswith("h"):
            params[key] = raw
        else:
            num = _awg_int(raw)
            if num is not None:
                params[key] = num
    if saw_iface and not any(k in params for k in ("h1", "h2", "h3", "h4")):
        params["_headers_omitted"] = True
    return params


def parse_awg_conf(text: str) -> dict:
    """Jc/H1–H4 из awg0.conf. PrivateKey, PresharedKey и PublicKey отбрасываются."""
    params = {}
    for line in (text or "").splitlines():
        if re.match(r"\s*(PrivateKey|PresharedKey|PublicKey)\s*=", line, re.I):
            continue
        hk = re.match(r"\s*HeaderProtectionKey\s*=\s*(\S+)", line, re.I)
        if hk:
            if hk.group(1).lower() not in ("(none)", "(null)", "off"):
                params["_header_protection"] = True
            continue
        flag = re.match(r"\s*(RandomTrailers|DisableCookies)\s*=\s*(\S+)", line, re.I)
        if flag and flag.group(2).lower() in ("on", "true", "yes", "1"):
            params["_random_trailers" if flag.group(1).lower() == "randomtrailers" else "_disable_cookies"] = True
            continue
        m = _AWG_CONF_RE.match(line)
        if not m:
            continue
        key = m.group(1).lower()
        raw = m.group(2)
        if key.startswith("h"):
            params[key] = raw
        else:
            num = _awg_int(raw)
            if num is not None:
                params[key] = num
    return params


def awg_params_from_sources(dump: str, meta: str) -> dict:
    """dump — живое состояние, conf — явные числа, show — подписи. Секреты в результат не попадают."""
    show, _, conf = (meta or "").partition(_AWG_SPLIT)
    merged = {}
    # dump и подписи awg show — живое состояние; файл конфига только заполняет пропуски.
    for src in (parse_awg_dump_params(dump), parse_awg_show(show), parse_awg_conf(conf)):
        for key, value in src.items():
            if str(key).startswith("_"):
                if key not in merged:
                    merged[key] = value
                continue
            if key not in merged:
                merged[key] = value
    return merged


def _modern_awg(params: dict) -> bool:
    """Новый AmneziaWG: ключ защиты заголовков, S3/S4 или RandomTrailers/DisableCookies.

    Сам ключ сюда не входит — только факт, что поле задано.
    """
    if params.get("_header_protection") or params.get("_random_trailers") or params.get("_disable_cookies"):
        return True
    return (params.get("s3") or 0) > 0 or (params.get("s4") or 0) > 0


def classify_exposure(proto: str, params: Optional[dict]) -> dict:
    """plain — чистый WireGuard; headers — старый AWG с H1–H4 = 1–4 без защиты заголовков;
    protected — новый AWG (ключ защиты или S3/S4); awg — свои H1–H4; unknown — не прочиталось.

    Это свойство интерфейса, не отдельного клиента. Значение HeaderProtectionKey не сохраняется.
    """
    params = dict(params or {})
    modern = _modern_awg(params)
    omitted = bool(params.pop("_headers_omitted", False))
    for key in list(params):
        if str(key).startswith("_"):
            params.pop(key, None)
    if modern:
        return {
            "exposure": "protected",
            "note": "Новый AmneziaWG: заголовки закрыты ключом защиты (или заданы S3/S4, RandomTrailers). "
                    "H1–H4 = 1–4 здесь норма и не значит «чистый WireGuard». Сам ключ монитор не хранит. "
                    "Параметры общие на интерфейс, не на каждого клиента.",
        }
    has_h = all(params.get("h%d" % i) not in (None, "") for i in (1, 2, 3, 4))
    if omitted and not has_h:
        has_h = True
        headers_default = True
    else:
        headers_default = has_h and all(_header_is_default(params.get("h%d" % i), i) for i in (1, 2, 3, 4))
    junk = any((params.get(k) or 0) > 0 for k in ("jc", "s1", "s2", "s3", "s4"))
    if has_h and not headers_default:
        return {
            "exposure": "awg",
            "note": "H1–H4 на интерфейсе не равны 1–4, заголовки не как у чистого WireGuard. "
                    "Клиент с другими H1–H4 сессию не установит, поэтому у кого handshake есть — "
                    "заголовки совпали с сервером. Свой Jc клиента по SSH не виден.",
        }
    if headers_default and junk:
        return {
            "exposure": "headers",
            "note": "Старый AmneziaWG без защиты заголовков: H1–H4 = 1–4. Мусор Jc/S1/S2 есть, "
                    "но сам handshake DPI часто узнаёт. Параметры общие на интерфейс, не на клиента.",
        }
    if headers_default and not junk:
        return {
            "exposure": "plain",
            "note": "Обфускации нет: H1–H4 = 1–4, Jc и S1/S2 нулевые или не заданы. "
                    "Любой клиент этого интерфейса светит порт как обычный WireGuard.",
        }
    if proto == "wireguard":
        return {
            "exposure": "plain",
            "note": "Контейнер WireGuard, не AmneziaWG. Handshake и размер пакетов как у обычного WG.",
        }
    return {
        "exposure": "unknown",
        "note": "Jc и H1–H4 не прочитались. Нельзя сказать, обфусцирован ли интерфейс.",
    }


def parse_clients_table(text: str) -> dict:
    """clientsTable Amnezia: JSON-массив [{"clientId": <pubkey>, "userData": {"clientName": ...}}]."""
    try:
        data = json.loads(text)
    except (ValueError, TypeError):
        return {}
    res = {}
    if isinstance(data, list):
        for item in data:
            if isinstance(item, dict) and item.get("clientId"):
                name = (item.get("userData") or {}).get("clientName")
                if name:
                    res[str(item["clientId"])] = str(name)
    return res


_UNBOUND_RE = re.compile(r"(?:^\[(\d+)\].*?)?info: ([0-9a-fA-F.:]+) (\S+?)\.? (\w+) IN\b")
_SKIP_DOMAINS = (".in-addr.arpa", ".ip6.arpa", ".local", ".lan", ".internal", "localhost")


def parse_dns_log(text: str) -> list:
    """Разбор журнала DNS-запросов. Поддерживаются:
    * AdGuard Home querylog.json: {"T":"2026-10-31T19:00:00+03:00","QH":"example.com","QT":"A","IP":"10.8.1.2",...}
    * Unbound с log-queries: yes: "[1730390000] unbound[1:0] info: 10.8.1.2 example.com. A IN"
    Возвращает список словарей {line, ts, ip, domain, qtype}; ts может быть None."""
    res = []
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        item = None
        if line.startswith("{"):
            try:
                d = json.loads(line)
            except ValueError:
                d = None
            if isinstance(d, dict) and d.get("QH") and d.get("IP"):
                ts = None
                try:
                    ts = datetime.fromisoformat(str(d.get("T", "")).replace("Z", "+00:00")).timestamp()
                except ValueError:
                    pass
                item = {"ts": ts, "ip": str(d["IP"]), "domain": str(d["QH"]), "qtype": str(d.get("QT", ""))}
        else:
            m = _UNBOUND_RE.search(line)
            if m:
                item = {"ts": float(m.group(1)) if m.group(1) else None, "ip": m.group(2),
                        "domain": m.group(3), "qtype": m.group(4)}
        if item:
            dom = item["domain"].rstrip(".").lower()
            if not dom or dom.endswith(_SKIP_DOMAINS) or "." not in dom:
                continue
            item["domain"] = dom
            item["line"] = line
            res.append(item)
    return res


_SLD = {"co", "com", "org", "net", "gov", "edu", "ac", "msk", "spb"}


def root_domain(domain: str) -> str:
    """Упрощённо приводит имя к «сайту»: rr1.sn-abc.googlevideo.com -> googlevideo.com, bbc.co.uk -> bbc.co.uk."""
    parts = domain.rstrip(".").lower().split(".")
    if len(parts) >= 3 and len(parts[-1]) == 2 and parts[-2] in _SLD:
        return ".".join(parts[-3:])
    return ".".join(parts[-2:])


def ip_to_client_map(peers: list) -> dict:
    """allowed-ips пира (10.8.1.2/32, ...) -> имя клиента."""
    m = {}
    for p in peers:
        for a in str(p.get("allowed_ips") or "").split(","):
            ip = a.strip().split("/")[0]
            if ip:
                m[ip] = p.get("client") or p.get("pubkey", "")[:8]
    return m


def attach_dns(res, text: str, status_if_empty: str = "no_log") -> None:
    """Разбирает журнал DNS и сопоставляет IP туннеля с клиентом."""
    entries = parse_dns_log(text)
    if not entries:
        res.dns_status = status_if_empty
        return
    m = ip_to_client_map(res.peers)
    for e in entries:
        e["client"] = m.get(e["ip"], e["ip"])
    res.dns = entries
    res.dns_status = "ok"


DNS_HISTORY_SEC = 24 * 3600
DNS_READ_BYTES = 524288          # хвост одного файла; вместе с архивами не больше ~50 МиБ
DNS_ARCHIVE_FILES = 96           # 24 ч при ротации раз в 15 минут
_DNS_MARK_MISSING = "AMNEZIA_DNS_ACTIVE_MISSING"
_DNS_MARK_FILE = "AMNEZIA_DNS_FILE"
_DNS_NOTES = {
    "no_log": "Файла журнала в контейнере amnezia-dns нет, и docker logs пуст. "
              "Запросы не пишутся, либо пишутся в путь, который программа ещё не знает.",
    "empty": "Журнал на сервере есть, но запросов в прочитанном окне нет. Это не «журнал выключен».",
    "unreadable": "Контейнер amnezia-dns работает, но прочитать журнал не удалось. "
                  "Программа ничего на сервере не меняет.",
    "unsupported": "Файл журнала прочитан, но строки запросов не распознаны. "
                   "Ожидается Unbound «[время] unbound[…] info: IP имя. A IN» или AdGuard querylog.json.",
}


def interpret_dns_capture(text: str, rc: int, now: float) -> dict:
    """Текст команды чтения → статус, записи не старше 24 ч и фактический охват.

    no_log — источника нет. empty — источник есть, запросов нет.
    unreadable — команда не выполнилась. unsupported — текст есть, формат чужой.
    Записи старше 24 ч отбрасываются и не достраиваются.
    """
    raw = text or ""
    if rc != 0 and not raw.strip():
        return {"status": "unreadable", "entries": [], "coverage_sec": None, "note": _DNS_NOTES["unreadable"]}
    active_missing = _DNS_MARK_MISSING in raw
    archive_count = raw.count(_DNS_MARK_FILE)
    body = []
    for line in raw.splitlines():
        s = line.strip()
        if s in (_DNS_MARK_MISSING, "AMNEZIA_DNS_ARCHIVES") or s.startswith(_DNS_MARK_FILE):
            continue
        if s.startswith("==>") and s.endswith("<=="):
            continue
        body.append(line)
    entries = parse_dns_log("\n".join(body))
    cutoff = now - DNS_HISTORY_SEC
    fresh = [e for e in entries if e["ts"] is None or e["ts"] >= cutoff]
    dropped_old = len(entries) - len(fresh)
    timed = [e["ts"] for e in fresh if e["ts"] is not None]
    if fresh:
        oldest = min(timed) if timed else None
        reach = (now - oldest) if oldest is not None else None
        note = None
        if reach is not None and reach < DNS_HISTORY_SEC - 1800:
            note = ("Показаны фактические %.1f ч. Более ранних строк в журнале сервера нет, "
                    "программа их не достраивает." % (reach / 3600.0))
        return {"status": "ok", "entries": fresh, "coverage_sec": reach, "note": note}
    if any(line.strip() for line in body):
        note = _DNS_NOTES["unsupported"]
        if dropped_old:
            note = "В журнале есть только запросы старше 24 часов. В окно суток они не входят."
            return {"status": "empty", "entries": [], "coverage_sec": None, "note": note}
        return {"status": "unsupported", "entries": [], "coverage_sec": None, "note": note}
    if (not active_missing) or archive_count:
        return {"status": "empty", "entries": [], "coverage_sec": None, "note": _DNS_NOTES["empty"]}
    return {"status": "no_log", "entries": [], "coverage_sec": None, "note": _DNS_NOTES["no_log"]}


def ip_is_nat(ip: str) -> bool:
    """Адрес, который Unbound видит после NAT контейнера, а не туннельный IP клиента.

    127.0.0.0/8 и ::1 — сам контейнер. 172.16.0.0/12 — типичная сеть docker.
    """
    s = (ip or "").strip().lower()
    if s in ("::1", "0:0:0:0:0:0:0:1"):
        return True
    if s.startswith("127."):
        return True
    parts = s.split(".")
    if len(parts) == 4 and parts[0] == "172":
        try:
            second = int(parts[1])
        except ValueError:
            return False
        return 16 <= second <= 31
    return False


_CT_FIRST = re.compile(r"src=(\S+)\s+dst=\S+\s+sport=\d+\s+dport=(\d+)")


def ip_is_private(ip: str) -> bool:
    """Адрес, который не является публичным назначением: туннель, docker, loopback, link-local."""
    s = (ip or "").strip().lower()
    if ip_is_nat(s) or s.startswith("169.254.") or s.startswith("192.168.") or s.startswith("10."):
        return True
    if s.startswith("100."):
        try:
            second = int(s.split(".")[1])
        except (ValueError, IndexError):
            return False
        return 64 <= second <= 127
    return False


_CT_FLOW = re.compile(r"\b(tcp|udp)\b.*?src=(\S+)\s+dst=(\S+)\s+sport=\d+\s+dport=(\d+)")
_CT_PB = re.compile(r"packets=(\d+)\s+bytes=(\d+)")


def parse_conntrack_flows(text: str, limit: int = 4000) -> list:
    """Первый кортеж соединения: туннельный src → публичный dst. Секретов в строке нет."""
    out = []
    for line in (text or "").splitlines():
        low = line.lower()
        if "tcp" not in low and "udp" not in low:
            continue
        m = _CT_FLOW.search(line)
        if not m:
            continue
        proto, src, dst, dport = m.group(1).lower(), m.group(2), m.group(3), int(m.group(4))
        if ip_is_nat(src) or ip_is_private(dst):
            continue
        pb = _CT_PB.search(line)
        out.append({
            "proto": proto, "src": src, "dst": dst, "dport": dport,
            "packets": int(pb.group(1)) if pb else 0,
            "bytes": int(pb.group(2)) if pb else 0,
        })
        if len(out) >= limit:
            break
    return out


def parse_conntrack_dns(text: str) -> dict:
    """Первый src у udp/53 в nf_conntrack или `conntrack -L` — IP до SNAT.

    Ответный кортеж (dport уже не 53) не считается. NAT-адреса источника пропускаются.
    """
    counts = {}
    for line in (text or "").splitlines():
        if "udp" not in line.lower():
            continue
        m = _CT_FIRST.search(line)
        if not m or m.group(2) != "53":
            continue
        ip = m.group(1)
        if ip_is_nat(ip):
            continue
        counts[ip] = counts.get(ip, 0) + 1
    return counts


def attribute_nat_dns(entries, flows, now: float) -> None:
    """Если в conntrack сейчас ровно один туннельный клиент, свежие строки журнала
    с docker-IP (не 127.0.0.1) относятся к нему. Старые строки и loopback не трогаем.
    """
    clients = []
    for f in flows or []:
        ip = f.get("ip") or ""
        name = f.get("client") or ""
        if not name or ip_is_nat(ip) or ip_is_nat(name):
            continue
        if name not in clients:
            clients.append(name)
    if len(clients) != 1:
        return
    only = clients[0]
    for e in entries or []:
        ip = str(e.get("ip") or "")
        if ip.startswith("127.") or ip == "::1" or not ip_is_nat(ip):
            continue
        ts = e.get("ts")
        if ts is not None and now - float(ts) > 120:
            continue
        e["client"] = only
        e["via_conntrack"] = True


def apply_dns_result(res, info: dict) -> None:
    m = ip_to_client_map(res.peers)
    for e in info["entries"]:
        e["client"] = m.get(e["ip"], e["ip"])
    res.dns = info["entries"]
    res.dns_status = info["status"]
    res.dns_note = info.get("note")
    res.dns_coverage_sec = info.get("coverage_sec")


def fmt_bytes(n: Optional[float], per_sec: bool = False) -> str:
    if n is None:
        return "—"
    units = ["Б", "КБ", "МБ", "ГБ", "ТБ"]
    n = float(n)
    i = 0
    while n >= 1024 and i < len(units) - 1:
        n /= 1024
        i += 1
    s = f"{n:.0f} {units[i]}" if i == 0 else f"{n:.1f} {units[i]}"
    return s + ("/с" if per_sec else "")


def fmt_duration(sec: Optional[float]) -> str:
    if sec is None:
        return "—"
    sec = int(sec)
    if sec < 60:
        return "<1 мин"
    d, r = divmod(sec, 86400)
    h, r = divmod(r, 3600)
    m = r // 60
    if d:
        return f"{d} д {h} ч"
    if h:
        return f"{h} ч {m} мин"
    return f"{m} мин"

# ---------------------------------------------------------------------------
# Доступ к серверу: только чтение
# ---------------------------------------------------------------------------

READ_ONLY_COMMANDS = {
    "uptime": "cat /proc/uptime",
    "loadavg": "cat /proc/loadavg",
    "nproc": "nproc",
    "meminfo": "cat /proc/meminfo",
    # два чтения с паузой 1 с: загрузка известна уже с первого опроса
    "stat": "head -1 /proc/stat; sleep 1; head -1 /proc/stat",
    "netdev": "cat /proc/net/dev",
    # docker_cmd подставляется из конфига ("docker" или "sudo -n docker")
    "docker_ps": "{docker} ps -a --format '{{{{.Names}}}}|{{{{.Status}}}}|{{{{.Image}}}}|{{{{.Ports}}}}'",
    "wg_dump": "{docker} exec {c} sh -c 'awg show all dump 2>/dev/null || wg show all dump'",
    # Подписи awg show и конфиг. Приватный ключ разбирается и сразу выбрасывается, в базу не пишется.
    "awg_meta": "{docker} exec {c} sh -c 'awg show all 2>/dev/null || wg show all; echo " + _AWG_SPLIT + "; "
                "cat /opt/amnezia/awg/awg0.conf /opt/amnezia/awg/wg0.conf /opt/amnezia/wireguard/wg0.conf 2>/dev/null'",
    # Только чтение таблицы соединений. Конфиг VPN и правила NAT не меняются.
    "conntrack": "{docker} exec {c} sh -c 'cat /proc/net/nf_conntrack 2>/dev/null || conntrack -L 2>/dev/null'",
    "clients": "{docker} exec {c} sh -c 'cat /opt/amnezia/{t}/clientsTable 2>/dev/null || "
               "cat /opt/amnezia/*/clientsTable 2>/dev/null'",
    # Только чтение. Активный журнал Amnezia Unbound и не более 96 ротированных файлов,
    # с каждого — не больше DNS_READ_BYTES. Старые пути AdGuard и /var/log/unbound остаются запасными.
    "dns_log": "{docker} exec {c} sh -c '"
               "tail -c " + str(DNS_READ_BYTES) + " /opt/unbound/etc/unbound/unbound.log 2>/dev/null "
               "|| echo " + _DNS_MARK_MISSING + "; "
               "for f in $(ls -1 /opt/unbound/etc/unbound/log-archive/unbound-*.log 2>/dev/null | sort | tail -n "
               + str(DNS_ARCHIVE_FILES) + "); do echo " + _DNS_MARK_FILE + "; tail -c " + str(DNS_READ_BYTES) + " \"$f\"; done; "
               "tail -n {n} /opt/adguardhome/work/data/querylog.json 2>/dev/null || "
               "tail -n {n} /var/log/unbound/unbound.log 2>/dev/null || tail -n {n} /var/log/unbound.log 2>/dev/null'",
    "dns_docker_logs": "{docker} logs --tail {n} {c}",
}
DNS_TAIL_LINES = 3000
# Белый список: любая команда, не начинающаяся с этих префиксов, будет отклонена.
_ALLOWED_RE = re.compile(
    r"^(cat /proc/|head -1 /proc/stat(; sleep 1; head -1 /proc/stat)?$|nproc$|"
    r"ping -c 2 -W 2 [A-Za-z0-9.:\[\]\-]+$|"
    r"(sudo -n )?docker (ps|exec \S+ sh -c '(awg|wg|cat|tail) )|"
    r"(sudo -n )?docker inspect -f '\{\{\.State\.Pid\}\}' [A-Za-z0-9][A-Za-z0-9_.-]{0,63}$|"
    r"(sudo -n )?docker logs --tail \d+ [\w.-]+$|"
    r"(sudo -n )?nsenter -t [1-9][0-9]{0,9} -n conntrack -L (-o extended|-f ipv4)$|"
    r"(sudo -n )?cat /proc/[1-9][0-9]{0,9}/net/nf_conntrack$|"
    r"(sudo -n )?nsenter -t [1-9][0-9]{0,9} -n timeout [1-9] tcpdump -i [A-Za-z][A-Za-z0-9_.:-]{0,14} "
    r"-n -c [1-9][0-9]{0,2} -l '(udp port 53|tcp\[13\] == 2)'$)")


class Runner:
    """Интерфейс выполнения команд на сервере."""
    def run(self, cmd: str) -> tuple:  # -> (rc, stdout, stderr)
        raise NotImplementedError

    def close(self):
        pass


# Одна сессия на сервер. Замок не даёт двум потокам читать один transport.
_SSH_SLOTS_GUARD = threading.Lock()
_SSH_SLOTS: dict = {}


def _ssh_alive(client) -> bool:
    try:
        transport = client.get_transport()
        return transport is not None and transport.is_active()
    except Exception:
        return False


def _ssh_slot(srv: ServerCfg) -> dict:
    tag = hashlib.sha256((srv.password or "").encode("utf-8")).hexdigest()[:16] if srv.password else ""
    key = (srv.host, int(srv.port), srv.user, srv.key_path or "", tag)
    with _SSH_SLOTS_GUARD:
        slot = _SSH_SLOTS.get(key)
        if slot is None:
            slot = {"lock": threading.Lock(), "client": None}
            _SSH_SLOTS[key] = slot
        return slot


class SSHRunner(Runner):
    def __init__(self, srv: ServerCfg):
        import poll_policy
        self.srv = srv
        self._connect_s, self._command_s = poll_policy.timeouts(srv.timeout)
        self._slot = _ssh_slot(srv)
        self._slot["lock"].acquire()
        self._held = True
        self._reused = False
        try:
            client = self._slot.get("client")
            if client is not None and _ssh_alive(client):
                self.client = client
                self._reused = True
            else:
                self._drop_client()
                self.client = self._connect()
                self._slot["client"] = self.client
        except Exception:
            self._release()
            raise

    def _connect(self):
        import paramiko  # импорт здесь, чтобы --demo и тесты работали без paramiko
        import hostkeys
        srv = self.srv
        client = paramiko.SSHClient()
        # Ключи хостов проверяет hostkeys.VerifyPolicy: свой known_hosts программы, затем (только
        # чтение) ~/.ssh/known_hosts. В SSHClient ключи не загружаются, поэтому paramiko всегда
        # передаёт ключ сервера в политику — до входа, пароль на чужой ключ не уходит.
        # Первый вход запоминает ключ (TOFU); AMNEZIA_STRICT_HOSTKEY=1 запрещает неизвестные хосты.
        known, source = hostkeys.lookup(srv.host, srv.port)
        policy = hostkeys.VerifyPolicy(srv.host, srv.port, known, source,
                                       strict=os.environ.get("AMNEZIA_STRICT_HOSTKEY") == "1")
        client.set_missing_host_key_policy(policy)
        try:
            client.connect(
                hostname=srv.host, port=srv.port, username=srv.user,
                key_filename=srv.key_path or None, password=srv.password or None,
                look_for_keys=not srv.password and not srv.key_path,
                allow_agent=not srv.password,
                timeout=self._connect_s, banner_timeout=self._connect_s, auth_timeout=self._connect_s,
                disabled_algorithms=hostkeys.disabled_algorithms_for(known),
            )
        except paramiko.SSHException as e:
            # Сервер больше не предлагает ни одного из известных типов ключа: это тоже смена ключа.
            if known and "host key" in str(e).lower() and not isinstance(e, paramiko.AuthenticationException):
                client.close()
                new_key = hostkeys.fetch_server_key(srv.host, srv.port, timeout=self._connect_s)
                raise hostkeys.HostKeyMismatch(srv.host, srv.port, new_key,
                                               hostkeys.known_fingerprints(known), source,
                                               type_changed=True) from None
            client.close()
            raise
        except Exception:
            client.close()
            raise
        if policy.accepted_new is not None:
            try:
                hostkeys.remember_first_key(srv.host, srv.port, policy.accepted_new)
            except Exception:
                log.warning("Не удалось сохранить ключ хоста %s", srv.host)
        return client

    def _drop_client(self):
        client = self._slot.get("client")
        self._slot["client"] = None
        if client is not None:
            try:
                client.close()
            except Exception:
                pass

    def _release(self):
        if self._held:
            self._held = False
            try:
                self._slot["lock"].release()
            except RuntimeError:
                pass

    def _exec(self, cmd: str) -> tuple:
        _, out, err = self.client.exec_command(cmd, timeout=self._command_s)
        rc = out.channel.recv_exit_status()
        return rc, out.read().decode("utf-8", "replace"), err.read().decode("utf-8", "replace")

    def run(self, cmd: str) -> tuple:
        import poll_policy
        if not _ALLOWED_RE.match(cmd):
            raise PermissionError(f"Команда не из белого списка read-only: {cmd!r}")
        try:
            return self._exec(cmd)
        except Exception as e:
            if not poll_policy.should_retry(0, self._reused, e):
                raise
            self._drop_client()
            self.client = self._connect()
            self._slot["client"] = self.client
            self._reused = False
            return self._exec(cmd)

    def close(self):
        # Сессию не рвём: следующий опрос того же сервера переиспользует её под тем же замком.
        self._release()


def tcp_latency(host: str, port: int, timeout: float = 5.0) -> Optional[float]:
    t0 = time.monotonic()
    try:
        with socket.create_connection((host, port), timeout=timeout):
            return round((time.monotonic() - t0) * 1000, 1)
    except OSError:
        return None


def icmp_ping(host: str, count: int = 2) -> Optional[float]:
    """Пинг с машины мониторинга (если есть утилита ping). Возвращает средний RTT в мс."""
    if sys.platform.startswith("win"):
        args = ["ping", "-n", str(count), "-w", "2000", host]
    else:
        args = ["ping", "-c", str(count), "-W", "2", host]
    try:
        r = subprocess.run(args, capture_output=True, text=True, timeout=10,
                           encoding=("oem" if sys.platform.startswith("win") else None), errors="replace",
                           # в .exe без консоли не показывать мелькающее окно ping.exe
                           creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    except (OSError, subprocess.TimeoutExpired):
        return None
    m = re.search(r"= [\d.]+/([\d.]+)/", r.stdout) or re.search(r"(?:Average|Среднее) = (\d+)", r.stdout)
    return float(m.group(1)) if m else None

# ---------------------------------------------------------------------------
# Хранилище
# ---------------------------------------------------------------------------

SCHEMA = """
CREATE TABLE IF NOT EXISTS polls (
  id INTEGER PRIMARY KEY, ts REAL, server TEXT, reachable INTEGER, ssh_ok INTEGER,
  tcp_ms REAL, ping_ms REAL, uptime_s REAL, load1 REAL, nproc INTEGER, cpu_pct REAL,
  mem_pct REAL, mem_used INTEGER, mem_total INTEGER, rx_bps REAL, tx_bps REAL,
  peers_total INTEGER, peers_online INTEGER, error TEXT);
CREATE TABLE IF NOT EXISTS containers (
  id INTEGER PRIMARY KEY, ts REAL, server TEXT, name TEXT, type TEXT, up INTEGER, status TEXT);
CREATE TABLE IF NOT EXISTS peers (
  id INTEGER PRIMARY KEY, ts REAL, server TEXT, container TEXT, pubkey TEXT, client TEXT,
  endpoint TEXT, handshake INTEGER, rx INTEGER, tx INTEGER, online INTEGER);
CREATE TABLE IF NOT EXISTS events (
  id INTEGER PRIMARY KEY, ts REAL, server TEXT, kind TEXT, subject TEXT, message TEXT);
CREATE TABLE IF NOT EXISTS state (key TEXT PRIMARY KEY, value TEXT);
CREATE TABLE IF NOT EXISTS dns (
  id INTEGER PRIMARY KEY, ts REAL, server TEXT, client TEXT, ip TEXT, domain TEXT, site TEXT, qtype TEXT);
CREATE TABLE IF NOT EXISTS block_checks (
  id INTEGER PRIMARY KEY, ts REAL, server TEXT, verdict TEXT, data TEXT);
CREATE TABLE IF NOT EXISTS hops (
  id INTEGER PRIMARY KEY, ts REAL, entry TEXT, exit TEXT, ping_ms REAL, ok INTEGER, error TEXT);
CREATE INDEX IF NOT EXISTS idx_block ON block_checks(server, ts);
CREATE INDEX IF NOT EXISTS idx_dns ON dns(server, ts);
CREATE INDEX IF NOT EXISTS idx_polls ON polls(server, ts);
CREATE INDEX IF NOT EXISTS idx_peers ON peers(server, ts);
CREATE INDEX IF NOT EXISTS idx_hops ON hops(entry, exit, ts);
CREATE INDEX IF NOT EXISTS idx_events ON events(ts);
CREATE TABLE IF NOT EXISTS dns_flows (
  id INTEGER PRIMARY KEY, ts REAL, server TEXT, client TEXT, ip TEXT, flows INTEGER);
CREATE INDEX IF NOT EXISTS idx_dns_flows ON dns_flows(server, ts);
CREATE TABLE IF NOT EXISTS ru_flows (
  id INTEGER PRIMARY KEY, ts REAL, server TEXT, client TEXT, src TEXT, dst TEXT,
  dport INTEGER, proto TEXT, packets INTEGER, bytes INTEGER, ru INTEGER);
CREATE INDEX IF NOT EXISTS idx_ru_flows ON ru_flows(server, ts);
"""


class Store:
    def __init__(self, path: str):
        self.path = path
        self.db = sqlite3.connect(path, timeout=30, check_same_thread=False)
        self.db.row_factory = sqlite3.Row
        if path != ":memory:":
            try:   # WAL: дашборд читает, пока агент пишет
                self.db.execute("PRAGMA journal_mode=WAL")
            except sqlite3.DatabaseError:
                pass
        self.db.executescript(SCHEMA)
        self._migrate_dns_line_key()
        self._purge_hash_state_keys()

    def _purge_hash_state_keys(self) -> None:
        """До 1.3.0 состояние серверов с DNS-журналом по ошибке писалось под ключом-хешем строки
        журнала (40 hex-символов). Такие записи никому не нужны — удаляем."""
        self.db.execute("DELETE FROM state WHERE length(key)=40 AND key NOT GLOB '*[^0-9a-f]*'")
        self.db.commit()

    def _migrate_dns_line_key(self) -> None:
        """Старые базы не знают line_key. Индекс нельзя создавать до ALTER: executescript
        падает на CREATE INDEX и миграция ниже не выполняется."""
        cols = [r[1] for r in self.db.execute("PRAGMA table_info(dns)")]
        if "line_key" not in cols:
            self.db.execute("ALTER TABLE dns ADD COLUMN line_key TEXT")
        self.db.execute("CREATE INDEX IF NOT EXISTS idx_dns_line ON dns(server, line_key)")
        self.db.commit()

    def get_state(self, key: str, default=None):
        r = self.db.execute("SELECT value FROM state WHERE key=?", (key,)).fetchone()
        return json.loads(r["value"]) if r else default

    def set_state(self, key: str, value):
        self.db.execute("INSERT OR REPLACE INTO state(key, value) VALUES (?,?)", (key, json.dumps(value)))

    def add_event(self, ts, server, kind, subject, message):
        self.db.execute("INSERT INTO events(ts, server, kind, subject, message) VALUES (?,?,?,?,?)",
                        (ts, server, kind, subject, message))

    def add_hops(self, ts, entry: str, hops: list) -> None:
        for h in hops or []:
            self.db.execute(
                "INSERT INTO hops(ts, entry, exit, ping_ms, ok, error) VALUES (?,?,?,?,?,?)",
                (ts, entry, h.get("exit"), h.get("ping_ms"), int(bool(h.get("ok"))), h.get("error")))

    def commit(self):
        self.db.commit()

# ---------------------------------------------------------------------------
# Опрос сервера
# ---------------------------------------------------------------------------

@dataclass
class PollResult:
    server: str
    ts: float
    reachable: bool = False
    ssh_ok: bool = False
    tcp_ms: Optional[float] = None
    ping_ms: Optional[float] = None
    uptime_s: Optional[float] = None
    load: Optional[tuple] = None
    nproc: Optional[int] = None
    cpu_raw: Optional[tuple] = None
    cpu_now: Optional[float] = None               # % по двум чтениям /proc/stat в одной команде
    mem: dict = field(default_factory=dict)
    net: dict = field(default_factory=dict)
    containers: list = field(default_factory=list)
    peers: list = field(default_factory=list)     # с полями container, client
    error: Optional[str] = None
    dns: list = field(default_factory=list)       # записи журнала DNS за доступное окно
    dns_status: str = "no_container"              # ok | empty | no_log | unreadable | unsupported | no_container
    dns_note: Optional[str] = None
    dns_coverage_sec: Optional[float] = None
    ports: Optional[list] = None                  # опубликованные порты VPN (None — не удалось прочитать)
    hops: list = field(default_factory=list)      # задержка вход→выход (только при режиме каскада)
    awg_ifaces: dict = field(default_factory=dict)  # контейнер -> {exposure, note}; без чисел Jc/H и без ключей
    dns_flows: list = field(default_factory=list)  # снимки conntrack: туннельный IP, который сейчас шлёт DNS
    ru_flows: list = field(default_factory=list)   # публичные назначения из conntrack, только если ru_watch
    ru_watch: bool = False
    ru_error: Optional[str] = None
    ru_note: Optional[str] = None
    ru_method: str = ""
    ru_install: bool = False
    dns_capture: list = field(default_factory=list)  # tcpdump: туннельный IP и домен


def _take_host_flows(res, runner, srv, container: str, dump: str, show: str) -> None:
    """Снимок с хоста. Ошибки одной команды не роняют опрос."""
    import host_flows
    iface = ""
    for peer in res.peers:
        if peer.get("container") == container and host_flows.IFACE_RE.fullmatch(peer.get("iface") or ""):
            iface = peer["iface"]
            break
    if not iface:
        iface = host_flows.iface_from_dump(dump) or host_flows.iface_from_show(show) or "awg0"
    info = host_flows.probe(runner.run, srv.docker_cmd, container, iface)
    res.ru_method = host_flows.better(info.get("method") or "none", res.ru_method or "none")
    note = info.get("note") or ""
    res.ru_note = (res.ru_note + " " + note).strip() if res.ru_note else note
    if info.get("ok"):
        res.ru_error = None
        res.ru_install = False
    elif not res.ru_method or res.ru_method == "none":
        res.ru_error = res.ru_note
        res.ru_install = bool(info.get("install"))
    known = ip_to_client_map(res.peers)
    text = info.get("text") or ""
    if text:
        for ip, n in parse_conntrack_dns(text).items():
            res.dns_flows.append({"client": known.get(ip) or ip, "ip": ip, "flows": n})
        for flow in parse_conntrack_flows(text):
            flow["client"] = known.get(flow["src"]) or flow["src"]
            res.ru_flows.append(flow)
    for q in host_flows.parse_tcpdump_dns(info.get("tcp_dns") or ""):
        if ip_is_nat(q["ip"]):
            continue
        res.dns_capture.append(q)
        res.dns_flows.append({"client": known.get(q["ip"]) or q["ip"], "ip": q["ip"], "flows": 1})
    for flow in host_flows.parse_tcpdump_syn(info.get("tcp_syn") or ""):
        if ip_is_nat(flow["src"]) or ip_is_private(flow["dst"]):
            continue
        flow["client"] = known.get(flow["src"]) or flow["src"]
        res.ru_flows.append(flow)


def collect(srv: ServerCfg, runner_factory: Callable[[ServerCfg], Runner], now: float,
            clients_map: dict, online_sec: int,
            probe: Optional[Callable[[ServerCfg], tuple]] = None,
            hop_targets: Optional[list] = None, ru_watch: bool = False) -> PollResult:
    import poll_policy
    res = PollResult(server=srv.name, ts=now, ru_watch=bool(ru_watch))
    if probe is None:
        res.tcp_ms = tcp_latency(srv.host, srv.port, poll_policy.TCP_S)
        res.ping_ms = icmp_ping(srv.host)
    else:
        res.tcp_ms, res.ping_ms = probe(srv)
    res.reachable = res.tcp_ms is not None or res.ping_ms is not None
    # Явный probe=(None, None) в тестах значит «сервер выключен» и SSH не трогаем.
    # Живой опрос при закрытом порте всё равно пробует SSH: короткая проверка порта бывает ложной.
    if probe is not None and res.tcp_ms is None:
        res.error = "SSH-порт недоступен"
        return res
    try:
        runner = runner_factory(srv)
    except Exception as e:  # ошибки аутентификации/сети; пароль в текст не попадает
        if type(e).__name__ == "HostKeyMismatch":
            res.error = ("SSH: ключ сервера изменился, опрос остановлен. Сверьте отпечаток в "
                         "Настройки → Проверить и нажмите «Доверять новому ключу», если смена ожидаема")
        else:
            res.error = f"SSH: {type(e).__name__}"
        return res
    try:
        res.ssh_ok = True
        def out(key, **kw):
            cmd = READ_ONLY_COMMANDS[key].format(docker=srv.docker_cmd, **kw)
            rc, o, e = runner.run(cmd)
            return o if rc == 0 else ""

        def soft(key, **kw):
            """Доп. чтение. Ошибка или таймаут не делают сервер недоступным."""
            try:
                return out(key, **kw)
            except Exception as e:
                log.info("%s: пропуск %s (%s)", srv.name, key, type(e).__name__)
                return ""

        def soft_run(cmd: str):
            try:
                return runner.run(cmd)
            except Exception as e:
                log.info("%s: пропуск команды (%s)", srv.name, type(e).__name__)
                return 1, "", ""
        res.uptime_s = parse_uptime_seconds(out("uptime"))
        res.load = parse_loadavg(out("loadavg"))
        try:
            res.nproc = int(out("nproc").strip())
        except ValueError:
            pass
        res.mem = parse_meminfo(out("meminfo"))
        stat_text = out("stat")
        res.cpu_raw = parse_proc_stat(stat_text)
        res.cpu_now = cpu_from_samples(stat_text)
        res.net = parse_net_dev(out("netdev"))
        rc, ps, err = runner.run(READ_ONLY_COMMANDS["docker_ps"].format(docker=srv.docker_cmd))
        if rc != 0:
            res.error = "docker ps не выполнен (нужны права: группа docker или sudo -n docker)"
        res.containers = parse_docker_ps(ps)
        ports = parse_published_ports(ps) if rc == 0 else None
        for c in res.containers:
            if c["type"] not in WG_TYPES or not c["up"]:
                continue
            names = dict(clients_map)
            names.update(parse_clients_table(soft("clients", c=shlex.quote(c["name"]), t=c["type"])))
            # общий маппинг из конфига имеет приоритет над clientsTable
            names.update(clients_map)
            dump = soft("wg_dump", c=shlex.quote(c["name"]))
            if ports is not None:   # контейнер в сети хоста: порт известен только из listen-port
                for lp in parse_wg_listen_ports(dump):
                    if not any(x["port"] == lp and x["proto"] == "udp" for x in ports):
                        ports.append({"container": c["name"], "type": c["type"], "port": lp, "proto": "udp"})
            for p in parse_wg_dump(dump, now, online_sec):
                p["container"] = c["name"]
                p["client"] = names.get(p["pubkey"], p["pubkey"][:8] + "…")
                res.peers.append(p)
            rc_m, meta, _err_m = soft_run(READ_ONLY_COMMANDS["awg_meta"].format(
                docker=srv.docker_cmd, c=shlex.quote(c["name"])))
            params = awg_params_from_sources(dump, meta if rc_m == 0 else "")
            res.awg_ifaces[c["name"]] = classify_exposure(c["type"], params)
            if ru_watch:
                try:
                    _take_host_flows(res, runner, srv, c["name"], dump, meta if rc_m == 0 else "")
                except Exception as e:
                    log.info("%s: пропуск conntrack (%s)", srv.name, type(e).__name__)
        res.ports = ports
        dns_c = next((c for c in res.containers if c["type"] == "dns" and c["up"]), None)
        if dns_c:
            q = shlex.quote(dns_c["name"])
            cmd = READ_ONLY_COMMANDS["dns_log"].format(docker=srv.docker_cmd, c=q, n=DNS_TAIL_LINES)
            rc, captured, _err = soft_run(cmd)
            info = interpret_dns_capture(captured or "", rc, now)
            if info["status"] == "no_log":
                rc2, o, e = soft_run(READ_ONLY_COMMANDS["dns_docker_logs"].format(
                    docker=srv.docker_cmd, c=q, n=DNS_TAIL_LINES))
                logs = ((o or "") + "\n" + (e or "")).strip()
                if rc2 != 0 and not logs:
                    info = {"status": "unreadable", "entries": [], "coverage_sec": None,
                            "note": _DNS_NOTES["unreadable"]}
                elif logs:
                    parsed = interpret_dns_capture(logs, 0, now)
                    if parsed["entries"]:
                        info = parsed
                    elif parsed["status"] == "unsupported":
                        info = parsed
                    else:
                        info = {"status": "no_log", "entries": [], "coverage_sec": None,
                                "note": _DNS_NOTES["no_log"]}
            apply_dns_result(res, info)
            if ru_watch:
                import host_flows
                attribute_nat_dns(res.dns, res.dns_flows, now)
                host_flows.attribute_domains(
                    res.dns, res.dns_capture, lambda ip: ip_to_client_map(res.peers).get(ip) or ip,
                    ip_is_nat, now)
        if hop_targets and res.ssh_ok:
            import cascade
            try:
                res.hops = cascade.collect_hops(runner, hop_targets)
            except Exception as e:
                log.info("%s: пропуск каскада (%s)", srv.name, type(e).__name__)
    except Exception as e:
        res.error = f"Ошибка опроса: {type(e).__name__}: {e}"
    finally:
        runner.close()
    return res

# ---------------------------------------------------------------------------
# Обработка: метрики, события, запись
# ---------------------------------------------------------------------------

def process(store: Store, cfg: Config, r: PollResult) -> list:
    """Сохраняет результат, сравнивает с предыдущим состоянием, возвращает список сообщений-событий."""
    events = []
    state_key = f"srv:{r.server}"
    prev = store.get_state(state_key, {})
    first = not prev

    def ev(kind, subject, msg):
        events.append(msg)
        store.add_event(r.ts, r.server, kind, subject, msg)

    # Основной путь — замер внутри одной команды; запасной — разница с прошлым опросом.
    cpu = r.cpu_now
    if cpu is None:
        cpu = cpu_percent(tuple(prev["cpu_raw"]) if prev.get("cpu_raw") else None, r.cpu_raw)
    dt = r.ts - prev.get("ts", r.ts)
    rx_bps, tx_bps = net_rates(prev.get("net"), r.net, dt) if r.ssh_ok else (None, None)
    online = [p for p in r.peers if p["online"]]

    store.db.execute(
        "INSERT INTO polls(ts, server, reachable, ssh_ok, tcp_ms, ping_ms, uptime_s, load1, nproc, cpu_pct,"
        " mem_pct, mem_used, mem_total, rx_bps, tx_bps, peers_total, peers_online, error)"
        " VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
        (r.ts, r.server, int(r.reachable), int(r.ssh_ok), r.tcp_ms, r.ping_ms, r.uptime_s,
         r.load[0] if r.load else None, r.nproc, cpu, r.mem.get("percent"), r.mem.get("used"),
         r.mem.get("total"), rx_bps, tx_bps, len(r.peers) if r.ssh_ok else None,
         len(online) if r.ssh_ok else None, r.error))
    for c in r.containers:
        store.db.execute("INSERT INTO containers(ts, server, name, type, up, status) VALUES (?,?,?,?,?,?)",
                         (r.ts, r.server, c["name"], c["type"], int(c["up"]), c["status"]))
    for p in r.peers:
        store.db.execute(
            "INSERT INTO peers(ts, server, container, pubkey, client, endpoint, handshake, rx, tx, online)"
            " VALUES (?,?,?,?,?,?,?,?,?,?)",
            (r.ts, r.server, p["container"], p["pubkey"], p["client"], p["endpoint"],
             p["handshake"], p["rx"], p["tx"], int(p["online"])))

    # --- доступность сервера
    up_now = r.ssh_ok
    was_up = prev.get("up")
    if was_up is not None and was_up != up_now:
        if up_now:
            ev("server_up", r.server, f"✅ {r.server}: сервер снова доступен")
        else:
            ev("server_down", r.server, f"🔴 {r.server}: сервер недоступен ({r.error or 'нет ответа'})")
    elif first and not up_now:
        ev("server_down", r.server, f"🔴 {r.server}: сервер недоступен ({r.error or 'нет ответа'})")

    new = {"ts": r.ts, "up": up_now, "cpu_raw": r.cpu_raw, "net": r.net,
           "containers": prev.get("containers", {}), "peers": prev.get("peers", {}),
           "cpu_alert": prev.get("cpu_alert", False), "mem_alert": prev.get("mem_alert", False)}

    if up_now:
        # --- контейнеры
        cur_c = {c["name"]: c["up"] for c in r.containers}
        prev_c = prev.get("containers", {})
        for name, is_up in cur_c.items():
            if name in prev_c and prev_c[name] != is_up:
                ev("container_" + ("up" if is_up else "down"), name,
                   f"{'✅' if is_up else '🔴'} {r.server}: контейнер {name} {'запущен' if is_up else 'остановлен'}")
            elif name not in prev_c and not first:
                ev("container_new", name, f"ℹ️ {r.server}: появился контейнер {name} "
                                          f"({'работает' if is_up else 'остановлен'})")
            elif first and not is_up:
                ev("container_down", name, f"🔴 {r.server}: контейнер {name} остановлен")
        for name in prev_c:
            if name not in cur_c:
                ev("container_gone", name, f"⚠️ {r.server}: контейнер {name} исчез")
        new["containers"] = cur_c

        # --- клиенты
        cur_p = {p["pubkey"]: {"online": p["online"], "client": p["client"], "c": p["container"]} for p in r.peers}
        prev_p = prev.get("peers", {})
        if not first:
            for pk, st in cur_p.items():
                was = prev_p.get(pk, {}).get("online", False)
                if st["online"] and not was:
                    peer = next(p for p in r.peers if p["pubkey"] == pk)
                    ep = f", {peer['endpoint'].rsplit(':', 1)[0]}" if peer["endpoint"] else ""
                    ev("client_connected", st["client"], f"🟢 {r.server}: подключился {st['client']} ({st['c']}{ep})")
                elif was and not st["online"]:
                    ev("client_disconnected", st["client"], f"⚪ {r.server}: отключился {st['client']} ({st['c']})")
        new["peers"] = cur_p

        # --- пороги
        if cpu is not None:
            was_hi = prev.get("cpu_alert", False)
            if not was_hi and cpu >= cfg.cpu_threshold:
                ev("cpu_high", r.server, f"🔥 {r.server}: высокая загрузка CPU {cpu:.0f}% (порог {cfg.cpu_threshold:.0f}%)")
                new["cpu_alert"] = True
            elif was_hi and cpu < cfg.cpu_threshold - 10:   # гистерезис 10 п.п.
                ev("cpu_ok", r.server, f"✅ {r.server}: CPU в норме ({cpu:.0f}%)")
                new["cpu_alert"] = False
        mp = r.mem.get("percent")
        if mp is not None:
            hi = mp >= cfg.mem_threshold
            if hi and not prev.get("mem_alert"):
                ev("mem_high", r.server, f"🔥 {r.server}: память занята на {mp:.0f}% (порог {cfg.mem_threshold:.0f}%)")
            elif not hi and prev.get("mem_alert"):
                ev("mem_ok", r.server, f"✅ {r.server}: память в норме ({mp:.0f}%)")
            new["mem_alert"] = hi

    # --- DNS: 24 ч, без повторной вставки тех же строк из ротированных файлов
    if up_now:
        new["dns_status"] = r.dns_status
        new["dns_note"] = r.dns_note
        new["dns_coverage_sec"] = r.dns_coverage_sec
        cutoff = r.ts - DNS_HISTORY_SEC
        store.db.execute("DELETE FROM dns WHERE server=? AND ts < ?", (r.server, cutoff))
        if r.dns:
            last = prev.get("dns_last")
            lines = [e["line"] for e in r.dns]
            start = 0
            if last and last in lines:
                start = len(lines) - lines[::-1].index(last)
            seen = set()
            for e in r.dns[start:]:
                if e["ts"] is not None and e["ts"] < cutoff:
                    continue
                line_key = hashlib.sha1(e["line"].encode("utf-8", "replace")).hexdigest()
                if line_key in seen:
                    continue
                seen.add(line_key)
                if store.db.execute("SELECT 1 FROM dns WHERE server=? AND line_key=?",
                                    (r.server, line_key)).fetchone():
                    continue
                store.db.execute(
                    "INSERT INTO dns(ts, server, client, ip, domain, site, qtype, line_key) VALUES (?,?,?,?,?,?,?,?)",
                    (e["ts"] or r.ts, r.server, e["client"], e["ip"], e["domain"],
                     root_domain(e["domain"]), e["qtype"], line_key))
            new["dns_last"] = lines[-1]
        else:
            new["dns_last"] = prev.get("dns_last")
        store.db.execute("DELETE FROM dns_flows WHERE server=? AND ts < ?", (r.server, cutoff))
        for f in r.dns_flows or []:
            store.db.execute(
                "INSERT INTO dns_flows(ts, server, client, ip, flows) VALUES (?,?,?,?,?)",
                (r.ts, r.server, f.get("client") or "", f.get("ip") or "", int(f.get("flows") or 0)))
        if r.ru_watch:
            import ru_traffic
            list_path = None
            if store.path and store.path != ":memory:":
                list_path = str(Path(store.path).parent / "ru-delegated.txt")
            nets = ru_traffic.load_ripe(list_path)
            store.db.execute("DELETE FROM ru_flows WHERE server=? AND ts < ?", (r.server, cutoff))
            for flow in r.ru_flows or []:
                ru = int(nets.contains(flow.get("dst") or ""))
                store.db.execute(
                    "INSERT INTO ru_flows(ts, server, client, src, dst, dport, proto, packets, bytes, ru) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?)",
                    (r.ts, r.server, flow.get("client") or "", flow.get("src") or "", flow.get("dst") or "",
                     int(flow.get("dport") or 0), flow.get("proto") or "", int(flow.get("packets") or 0),
                     int(flow.get("bytes") or 0), ru))
            new["ru_error"] = r.ru_error
            new["ru_note"] = r.ru_note
            new["ru_method"] = r.ru_method
            new["ru_install"] = bool(r.ru_install)
        else:
            new["ru_error"] = None
            new["ru_note"] = None
            new["ru_method"] = ""
            new["ru_install"] = False
    else:
        new["dns_status"] = prev.get("dns_status", "no_container")
        new["dns_note"] = prev.get("dns_note")
        new["dns_coverage_sec"] = prev.get("dns_coverage_sec")
        new["dns_last"] = prev.get("dns_last")

    # --- порты VPN для проверки блокировок (только то, что уже видно в docker ps / wg dump)
    new["ports"] = r.ports if (up_now and r.ports is not None) else prev.get("ports")
    # Оценка обфускации интерфейса. Числа Jc/H и ключи сюда не входят.
    if up_now:
        new["awg_ifaces"] = {k: {"exposure": v.get("exposure"), "note": v.get("note")}
                             for k, v in (r.awg_ifaces or {}).items()}
    else:
        new["awg_ifaces"] = prev.get("awg_ifaces") or {}

    if up_now:
        for subject, msg in _risk_messages(cfg, r, store):
            ev("ru_risk", subject, msg)

    store.set_state(state_key, new)
    store.commit()
    return events


def _risk_messages(cfg: Config, r: PollResult, store: Store) -> list:
    """Предупреждения о российском трафике на зарубежном сервере. Ошибки разбора не роняют опрос."""
    try:
        import risk_alert
        import ru_traffic
        import theme
        srv = next((s for s in cfg.servers if s.name == r.server), None)
        country = (getattr(srv, "country", None) or "") if srv else ""
        if not country:
            country = theme.detect_country(r.server, "", "", False)[0]
        buckets = {}
        for e in r.dns or []:
            if ip_is_nat(e.get("ip") or ""):
                continue
            client = e.get("client") or ""
            slot = buckets.setdefault(client, {"n": 0, "ru": 0, "doms": []})
            slot["n"] += 1
            dom = e.get("domain") or ""
            if dom:
                slot["doms"].append(dom)
                if ru_traffic.domain_is_ru(dom):
                    slot["ru"] += 1
        return risk_alert.pending(
            store, r.server, country, r.ts, buckets, getattr(cfg, "ru_risk_pct", 20.0))
    except Exception:
        log.error("предупреждение о риске не записалось")
        return []

# ---------------------------------------------------------------------------
# Уведомления
# ---------------------------------------------------------------------------

class Notifier:
    def __init__(self, cfg: Config, force_print: bool = False):
        self.token, self.chat = cfg.telegram_token, cfg.telegram_chat_id
        self.enabled = bool(self.token and self.chat) and not force_print

    def send(self, text: str):
        if not self.enabled:
            print(text)
            return
        import requests
        for chunk in [text[i:i + 3900] for i in range(0, len(text), 3900)]:
            try:
                r = requests.post(f"https://api.telegram.org/bot{self.token}/sendMessage",
                                  json={"chat_id": self.chat, "text": chunk,
                                        "disable_web_page_preview": True}, timeout=15)
                if r.status_code != 200:
                    log.error("Telegram ответил %s", r.status_code)  # токен не логируем
                    print(text)
            except Exception as e:
                log.error("Ошибка отправки в Telegram: %s", type(e).__name__)
                print(text)

# ---------------------------------------------------------------------------
# Сводка
# ---------------------------------------------------------------------------

def build_summary(store: Store, cfg: Config, hours: float = 24, now: Optional[float] = None) -> str:
    now = now or time.time()
    since = now - hours * 3600
    db = store.db
    lines = [f"📊 Сводка AmneziaVPN за {hours:g} ч — {datetime.fromtimestamp(now).strftime('%d.%m.%Y %H:%M')}"]
    for srv in cfg.servers:
        n = srv.name
        last = db.execute("SELECT * FROM polls WHERE server=? ORDER BY ts DESC LIMIT 1", (n,)).fetchone()
        if not last:
            lines += ["", f"▪️ {n}: нет данных"]
            continue
        agg = db.execute(
            "SELECT COUNT(*) total, SUM(ssh_ok) ok, AVG(cpu_pct) cpu, MAX(cpu_pct) cpu_max, AVG(mem_pct) mem,"
            " MAX(peers_online) peak, AVG(rx_bps) rx, AVG(tx_bps) tx, AVG(tcp_ms) lat"
            " FROM polls WHERE server=? AND ts>=?", (n, since)).fetchone()
        avail = 100.0 * (agg["ok"] or 0) / agg["total"] if agg["total"] else 0
        status = "🟢 работает" if last["ssh_ok"] else "🔴 НЕДОСТУПЕН"
        lines += ["", f"▪️ {n} — {status}"]
        lines.append(f"   Доступность {avail:.1f}% ({agg['ok'] or 0}/{agg['total']} опросов), "
                     f"задержка SSH {agg['lat']:.0f} мс" if agg["lat"] is not None else
                     f"   Доступность {avail:.1f}% ({agg['ok'] or 0}/{agg['total']} опросов)")
        if last["ssh_ok"]:
            lines.append(f"   Аптайм {fmt_duration(last['uptime_s'])}, load {last['load1']}"
                         f" на {last['nproc']} ядр.")
            cpu_s = f"CPU сейчас {last['cpu_pct']:.0f}%" if last["cpu_pct"] is not None else "CPU сейчас —"
            if agg["cpu"] is not None:
                cpu_s += f" (сред. {agg['cpu']:.0f}%, макс. {agg['cpu_max']:.0f}%)"
            lines.append(f"   {cpu_s}; RAM {last['mem_pct']}% ({fmt_bytes(last['mem_used'])} из "
                         f"{fmt_bytes(last['mem_total'])})")
            lines.append(f"   Сеть сейчас ↓{fmt_bytes(last['rx_bps'], True)} ↑{fmt_bytes(last['tx_bps'], True)}"
                         f"; в среднем ↓{fmt_bytes(agg['rx'], True)} ↑{fmt_bytes(agg['tx'], True)}")
            cs = db.execute("SELECT name, up FROM containers WHERE server=? AND ts=? ORDER BY name",
                            (n, last["ts"])).fetchall()
            if cs:
                lines.append("   Контейнеры: " + ", ".join(f"{c['name']} {'✅' if c['up'] else '❌'}" for c in cs))
            ps = db.execute("SELECT * FROM peers WHERE server=? AND ts=? ORDER BY online DESC, client",
                            (n, last["ts"])).fetchall()
            on = [p for p in ps if p["online"]]
            lines.append(f"   Клиенты онлайн: {len(on)} из {len(ps)} (пик за период {agg['peak'] or 0})")
            for p in ps:
                if p["online"]:
                    lines.append(f"     🟢 {p['client']} — {fmt_duration(now - p['handshake'])} назад, "
                                 f"трафик ↓{fmt_bytes(p['tx'])} ↑{fmt_bytes(p['rx'])}")
                else:
                    seen = f"был {fmt_duration(now - p['handshake'])} назад" if p["handshake"] else "ни разу не подключался"
                    lines.append(f"     ⚪ {p['client']} — {seen}")
        elif last["error"]:
            lines.append(f"   Причина: {last['error']}")
    evs = db.execute("SELECT ts, message FROM events WHERE ts>=? ORDER BY ts", (since,)).fetchall()
    lines += ["", f"🔔 События за период: {len(evs)}"]
    for e in evs[-15:]:
        lines.append(f"   {datetime.fromtimestamp(e['ts']).strftime('%d.%m %H:%M')} {e['message']}")
    if len(evs) > 15:
        lines.append(f"   … и ещё {len(evs) - 15}")
    return "\n".join(lines)

# ---------------------------------------------------------------------------
# CLI
# ---------------------------------------------------------------------------

def do_check(cfg: Config, store: Store, notifier: Notifier, runner_factory=None, probe=None, now=None) -> list:
    runner_factory = runner_factory or SSHRunner
    all_events = []
    from concurrent.futures import ThreadPoolExecutor
    ts = now or time.time()
    import cascade
    hop_map = cascade.hop_targets(getattr(cfg, "cascade", None), cfg.servers)
    with ThreadPoolExecutor(max_workers=min(8, len(cfg.servers))) as pool:   # серверы опрашиваются параллельно
        ru_on = bool(getattr(cfg, "ru_watch", False))
        results = list(pool.map(lambda s: collect(s, runner_factory, ts, cfg.clients,
                                                  cfg.handshake_online_sec, probe,
                                                  hop_map.get(s.name), ru_on), cfg.servers))
    for srv, r in zip(cfg.servers, results):
        log.info("%s: ssh_ok=%s peers=%d/%d err=%s", srv.safe(), r.ssh_ok,
                 sum(p["online"] for p in r.peers), len(r.peers), r.error)
        all_events += process(store, cfg, r)
        if r.hops:
            store.add_hops(r.ts, r.server, r.hops)
            store.commit()
    if all_events:
        notifier.send("\n".join(all_events))
    return all_events


def maybe_daily(cfg: Config, store: Store, notifier: Notifier):
    if cfg.daily_summary_hour is None:
        return
    now = datetime.now()
    today = now.strftime("%Y-%m-%d")
    if now.hour >= int(cfg.daily_summary_hour) and store.get_state("daily_sent") != today:
        notifier.send(build_summary(store, cfg, 24))
        store.set_state("daily_sent", today)
        store.commit()


def run_dashboard(args) -> int:
    import dashboard
    import dashboard_api
    if args.demo:
        import demo_data
        db_path, cfg, now = demo_data.demo_store(args.db)
        print("ДЕМО-РЕЖИМ: панель показывает тестовые данные.")
    else:
        try:
            cfg = load_config(args.config)
        except ConfigError as e:
            print(f"Ошибка конфигурации: {e}", file=sys.stderr)
            return 2
        db_path = args.db or cfg.db_path
        Store(db_path).db.close()          # создать схему, если базы ещё нет
    if args.export_html:
        st = Store(db_path)
        snap = dashboard_api.api_snapshot(st, cfg)
        Path(args.export_html).write_text(dashboard.render_html(snap, demo=args.demo), encoding="utf-8")
        print(f"Сохранено: {args.export_html}")
        return 0
    bg = None
    if args.with_monitor and not args.demo:
        def bg():
            store, notifier = Store(db_path), Notifier(cfg)
            while True:
                t0 = time.time()
                try:
                    do_check(cfg, store, notifier)
                    maybe_daily(cfg, store, notifier)
                except Exception as e:
                    log.exception("Ошибка цикла: %s", e)
                time.sleep(max(1, cfg.interval - (time.time() - t0)))
    dashboard.serve(lambda: Store(db_path), cfg, args.host, args.port, bg, demo=args.demo)
    return 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description="Мониторинг серверов AmneziaVPN (только чтение)")
    ap.add_argument("-c", "--config", default=os.environ.get("AMNEZIA_MONITOR_CONFIG", "servers.yaml"))
    ap.add_argument("--db", help="путь к SQLite (по умолчанию из конфига)")
    ap.add_argument("--demo", "--dry-run", dest="demo", action="store_true",
                    help="встроенные тестовые данные, без подключения к серверам и без Telegram")
    ap.add_argument("-v", "--verbose", action="store_true")
    sub = ap.add_subparsers(dest="cmd", required=True)
    sub.add_parser("check", help="один проход опроса")
    sub.add_parser("run", help="цикл опроса с интервалом из конфига")
    sp = sub.add_parser("summary", help="сводка по истории")
    sp.add_argument("--hours", type=float, default=24)
    sp.add_argument("--send", action="store_true", help="отправить в Telegram (если настроен)")
    dp = sub.add_parser("dashboard", help="веб-панель (по умолчанию http://127.0.0.1:8765)")
    dp.add_argument("--host", default="127.0.0.1", help="адрес; 0.0.0.0 — доступ из сети (без пароля!)")
    dp.add_argument("--port", type=int, default=8765)
    dp.add_argument("--with-monitor", action="store_true", help="заодно опрашивать серверы (как run) в фоне")
    dp.add_argument("--export-html", metavar="FILE", help="сохранить статичный HTML с данными и выйти")
    app = sub.add_parser("app", help="режим приложения: опрос + панель + настройки; на Windows — своё окно")
    import app_main
    app_main.add_args(app)
    args = ap.parse_args(argv)
    if args.cmd == "app":
        return app_main.run(args)
    logging.basicConfig(level=logging.INFO if args.verbose else logging.WARNING,
                        format="%(asctime)s %(levelname)s %(message)s")

    if args.cmd == "dashboard":
        return run_dashboard(args)
    if args.demo:
        import demo_data
        return demo_data.run_demo(args)

    try:
        cfg = load_config(args.config)
    except ConfigError as e:
        print(f"Ошибка конфигурации: {e}", file=sys.stderr)
        return 2
    store = Store(args.db or cfg.db_path)
    notifier = Notifier(cfg)

    if args.cmd == "check":
        evs = do_check(cfg, store, notifier)
        if not evs:
            print("Опрос выполнен, изменений нет.")
        return 0
    if args.cmd == "summary":
        text = build_summary(store, cfg, args.hours)
        if args.send:
            notifier.send(text)
        else:
            print(text)
        return 0
    if args.cmd == "run":
        print(f"Мониторинг запущен: {len(cfg.servers)} серв., интервал {cfg.interval} с. Ctrl+C — выход.")
        while True:
            t0 = time.time()
            try:
                do_check(cfg, store, notifier)
                maybe_daily(cfg, store, notifier)
            except Exception as e:
                log.exception("Ошибка цикла: %s", e)
            time.sleep(max(1, cfg.interval - (time.time() - t0)))
    return 0


if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    sys.exit(main())
