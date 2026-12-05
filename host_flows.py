# -*- coding: utf-8 -*-
"""Таблица соединений контейнера AmneziaWG читается с хоста, в его сетевом пространстве.

Порядок, только чтение: nsenter + conntrack, затем /proc/<pid>/net/nf_conntrack,
затем короткий tcpdump. Конфиг VPN, NAT и контейнеры не меняются.
"""
from __future__ import annotations

import re

CONTAINER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
IFACE_RE = re.compile(r"^[A-Za-z][A-Za-z0-9_.:-]{0,14}$")
PID_RE = re.compile(r"^[1-9][0-9]{0,9}$")
TCPDUMP_SECONDS = 4
TCPDUMP_COUNT = 30

_TD_DNS = re.compile(
    r"\bIP (\d{1,3}(?:\.\d{1,3}){3})\.\d+ > \S+?: \d+\+ [A-Za-z0-9]+\? (\S+)")
_TD_SYN = re.compile(
    r"\bIP (\d{1,3}(?:\.\d{1,3}){3})\.\d+ > (\d{1,3}(?:\.\d{1,3}){3})\.(\d+): Flags \[S")
_RANK = {"none": 0, "tcpdump": 1, "proc": 2, "host_conntrack": 3}


def inspect_command(docker_cmd: str, name: str) -> str:
    if not CONTAINER_RE.fullmatch(name or ""):
        raise ValueError("имя контейнера не принято")
    return "%s inspect -f '{{.State.Pid}}' %s" % (docker_cmd, name)


def conntrack_command(prefix: str, pid: str, ipv4: bool = False) -> str:
    if not PID_RE.fullmatch(pid or ""):
        raise ValueError("pid")
    flag = "-f ipv4" if ipv4 else "-o extended"
    return "%snsenter -t %s -n conntrack -L %s" % (prefix, pid, flag)


def proc_command(prefix: str, pid: str) -> str:
    if not PID_RE.fullmatch(pid or ""):
        raise ValueError("pid")
    return "%scat /proc/%s/net/nf_conntrack" % (prefix, pid)


def tcpdump_command(prefix: str, pid: str, iface: str, dns: bool) -> str:
    if not PID_RE.fullmatch(pid or "") or not IFACE_RE.fullmatch(iface or ""):
        raise ValueError("pid или интерфейс")
    filt = "udp port 53" if dns else "tcp[13] == 2"
    return "%snsenter -t %s -n timeout %d tcpdump -i %s -n -c %d -l '%s'" % (
        prefix, pid, TCPDUMP_SECONDS, iface, TCPDUMP_COUNT, filt)


def iface_from_show(text: str) -> str:
    for line in (text or "").splitlines():
        m = re.match(r"^\s*interface:\s+(\S+)", line, re.I)
        if m and IFACE_RE.fullmatch(m.group(1)):
            return m.group(1)
    return ""


def iface_from_dump(text: str) -> str:
    for line in (text or "").splitlines():
        name = line.split("\t", 1)[0].strip()
        if IFACE_RE.fullmatch(name):
            return name
    return ""


def parse_tcpdump_dns(text: str) -> list:
    """Туннельный IP и имя запроса из короткого захвата. Ответов DNS здесь нет."""
    out = []
    for m in _TD_DNS.finditer(text or ""):
        domain = m.group(2).rstrip(".").lower()
        if domain and "." in domain:
            out.append({"ip": m.group(1), "domain": domain})
    return out


def parse_tcpdump_syn(text: str) -> list:
    """Первый TCP-пакет: туннельный src и публичный dst. Полезной нагрузки нет."""
    out = []
    for m in _TD_SYN.finditer(text or ""):
        out.append({
            "proto": "tcp", "src": m.group(1), "dst": m.group(2), "dport": int(m.group(3)),
            "packets": 1, "bytes": 0,
        })
    return out


def attribute_domains(entries, queries, name_of, is_nat, now: float) -> None:
    """Свежие строки журнала с docker-IP: домен из tcpdump, если его спросил один клиент."""
    who = {}
    for q in queries or []:
        ip = q.get("ip") or ""
        domain = (q.get("domain") or "").rstrip(".").lower()
        if not domain or is_nat(ip):
            continue
        name = name_of(ip) or ip
        if is_nat(name):
            continue
        who.setdefault(domain, set()).add(name)
    for e in entries or []:
        ip = str(e.get("ip") or "")
        if not is_nat(ip) or ip.startswith("127.") or ip == "::1":
            continue
        client = str(e.get("client") or "")
        if client and not is_nat(client) and client != ip:
            continue
        ts = e.get("ts")
        if ts is not None and now - float(ts) > 120:
            continue
        names = who.get((e.get("domain") or "").rstrip(".").lower())
        if names and len(names) == 1:
            e["client"] = next(iter(names))
            e["via_conntrack"] = True


def _call(run, cmd):
    try:
        rc, out, err = run(cmd)
    except Exception as e:
        return 126, "", type(e).__name__
    return int(rc or 0), out or "", err or ""


def _blob(out: str, err: str) -> str:
    return ((out or "") + "\n" + (err or "")).strip()


def _denied(text: str) -> bool:
    t = text.lower()
    return "permission denied" in t or "operation not permitted" in t or "must be root" in t


def _not_found(text: str) -> bool:
    t = text.lower()
    return "not found" in t or "no such file or directory" in t


def _empty(method: str, note: str, **extra) -> dict:
    row = {
        "ok": method != "none", "method": method, "note": note, "install": False,
        "conntrack_missing": False, "text": "", "tcp_dns": "", "tcp_syn": "",
        "denied": False, "nsenter_missing": False,
    }
    row.update(extra)
    return row


def _via_conntrack(run, prefix: str, pid: str, container: str) -> dict:
    missing = False
    nsenter_missing = False
    for ipv4 in (False, True):
        _rc, out, err = _call(run, conntrack_command(prefix, pid, ipv4))
        blob = _blob(out, err)
        low = blob.lower()
        if "nsenter" in low and _not_found(low):
            nsenter_missing = True
            break
        if _denied(blob):
            return _empty("none", "Нет прав читать сеть контейнера %s." % container, denied=True)
        if _not_found(low) and "conntrack" in low:
            missing = True
            break
        return _empty(
            "host_conntrack",
            "Conntrack с хоста (nsenter, контейнер %s)." % container,
            ok=True, text=out)
    rc, out, err = _call(run, proc_command(prefix, pid))
    blob = _blob(out, err)
    if _denied(blob):
        return _empty("none", "Нет прав читать /proc контейнера %s." % container,
                      denied=True, conntrack_missing=missing, nsenter_missing=nsenter_missing)
    if rc == 0 and out.strip():
        why = " Команда conntrack на хосте не ответила." if missing or nsenter_missing else ""
        return _empty(
            "proc",
            "Conntrack с хоста (таблица /proc, контейнер %s).%s" % (container, why),
            ok=True, text=out, conntrack_missing=missing)
    if nsenter_missing:
        return _empty("none", "На хосте нет nsenter, контейнер %s." % container, nsenter_missing=True)
    if missing:
        return _empty("none", "На хосте нет команды conntrack, контейнер %s." % container,
                      conntrack_missing=True)
    return _empty("none", "Conntrack контейнера %s не ответил." % container)


def _via_tcpdump(run, prefix: str, pid: str, iface: str, container: str, prior: str) -> dict:
    iface = iface if IFACE_RE.fullmatch(iface or "") else "awg0"
    got = {"dns": "", "syn": ""}
    for dns, key in ((True, "dns"), (False, "syn")):
        rc, out, err = _call(run, tcpdump_command(prefix, pid, iface, dns))
        blob = _blob(out, err)
        low = blob.lower()
        if _not_found(low) and ("tcpdump" in low or "nsenter" in low or "timeout" in low):
            return _empty(
                "none",
                prior + " tcpdump на хосте тоже нет.",
                install=True, conntrack_missing=True)
        if _denied(blob):
            return _empty("none", prior + " tcpdump: нет прав.", conntrack_missing=True, denied=True)
        got[key] = blob
    return _empty(
        "tcpdump",
        "tcpdump на интерфейсе %s (контейнер %s). %s" % (iface, container, prior),
        ok=True, tcp_dns=got["dns"], tcp_syn=got["syn"], conntrack_missing=True)


def probe(run, docker_cmd: str, container: str, iface: str = "") -> dict:
    """Один контейнер. run(cmd) -> (rc, stdout, stderr). Ничего не устанавливает."""
    if not CONTAINER_RE.fullmatch(container or ""):
        return _empty("none", "Имя контейнера не принято.")
    _rc, out, _err = _call(run, inspect_command(docker_cmd, container))
    pid = (out or "").strip().split()[-1] if (out or "").strip() else ""
    if not PID_RE.fullmatch(pid):
        return _empty("none", "Не удалось узнать PID контейнера %s." % container)
    sudo = str(docker_cmd).strip() == "sudo -n docker"
    first = _via_conntrack(run, "sudo -n " if sudo else "", pid, container)
    if first["ok"]:
        return first
    if first.get("denied") and not sudo:
        second = _via_conntrack(run, "sudo -n ", pid, container)
        if second["ok"]:
            return second
        first = second
    if first.get("nsenter_missing"):
        return first
    prefix = "sudo -n " if sudo or first.get("denied") else ""
    return _via_tcpdump(run, prefix, pid, iface, container, first["note"])


def better(method: str, other: str) -> str:
    return method if _RANK.get(method, 0) >= _RANK.get(other, 0) else other
