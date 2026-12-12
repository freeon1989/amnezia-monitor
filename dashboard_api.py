# -*- coding: utf-8 -*-
"""Агрегации для веб-панели: читают только SQLite-историю (никаких подключений к серверам)."""
from __future__ import annotations

import re
import time
from collections import defaultdict

import os

import blockcheck
import theme
from typing import Optional

DNS_NOTES = {
    "no_container": "На сервере нет контейнера amnezia-dns, поэтому сайты определить нельзя. "
                    "Сам VPN (WireGuard/AmneziaWG) видит только объём трафика, а не адреса сайтов.",
    "no_log": "Журнал DNS на сервере не найден: нет файла Unbound и пустой вывод docker logs. "
              "В приложении его можно включить кнопкой «Включить DNS-журнал» в карточке сервера "
              "(хранение около 24 часов, потолок 50 МБ). Это история посещений ваших пользователей — предупредите их.",
    "empty": "Журнал DNS на сервере есть, но запросов в прочитанном окне нет.",
    "unreadable": "Журнал DNS есть, но прочитать его не удалось. Это не значит, что он выключен.",
    "unsupported": "Журнал DNS прочитан, но его формат не распознан.",
    "nodata": "Данных пока нет — дождитесь первого опроса.",
}

# Сколько строк отдавать в панель. В базу пишется всё окно 24 ч, здесь — край по частоте и по времени.
DNS_CLIENT_CAP = 80
DNS_DOMAINS_PER_CLIENT = 100
DNS_DOMAIN_CAP = 200
DNS_WHO_CAP = 16

_IPV4 = re.compile(r"^(?:\d{1,3}\.){3}\d{1,3}$")
_IPV6 = re.compile(r"^[0-9a-fA-F:]+$")


def client_name_mapped(name: str) -> bool:
    """False, если вместо имени пира в журнале остался сам IP источника."""
    s = (name or "").strip()
    if not s:
        return False
    if _IPV4.match(s):
        return False
    if ":" in s and _IPV6.match(s):
        return False
    return True


def _ts(value):
    if value is None:
        return None
    return float(value)


def _pick_rows(items: list, cap: int) -> tuple:
    """Оставляет самые частые и самые свежие, чтобы обе сортировки видели свой край."""
    if len(items) <= cap:
        return list(items), False
    by_n = sorted(items, key=lambda d: (-d["n"], -(_ts(d.get("last_ts")) or 0), d.get("domain") or d.get("client") or ""))
    by_t = sorted(items, key=lambda d: (-(_ts(d.get("last_ts")) or 0), -d["n"], d.get("domain") or d.get("client") or ""))
    fresh_slots = max(1, cap // 3)
    freq_slots = cap - fresh_slots
    chosen, seen = [], set()

    def key(d):
        if d.get("domain"):
            return "d:" + d["domain"]
        return "c:" + str(d.get("client") or "")

    for d in by_n[:freq_slots]:
        chosen.append(d)
        seen.add(key(d))
    for d in by_t:
        k = key(d)
        if k in seen:
            continue
        chosen.append(d)
        seen.add(k)
        if len(chosen) >= cap:
            break
    return chosen, True


def dns_activity_from_groups(groups) -> dict:
    """Группы (client, ip, domain, site, n, last_ts) → списки «клиент → домены» и «домен → клиенты».

    Имя клиента уже записано при опросе: allowed-ips пира совпал с IP строки Unbound,
    имя взято из clientsTable или из clients в конфиге. Если совпадения не было, client — сам IP.
    """
    per = {}
    by_dom = {}
    unmapped = 0
    for g in groups:
        client = str(g["client"] or "")
        ip = str(g["ip"] or "")
        domain = str(g["domain"] or "")
        site = str(g["site"] or domain)
        n = int(g["n"] or 0)
        last = _ts(g["last_ts"])
        if not domain or n <= 0:
            continue
        mapped = client_name_mapped(client)
        if not mapped:
            unmapped += n
        slot = per.setdefault(client, {"ips": set(), "domains": {}})
        if ip:
            slot["ips"].add(ip)
        dslot = slot["domains"].setdefault(domain, {"site": site, "n": 0, "last_ts": None})
        dslot["n"] += n
        if last is not None and (dslot["last_ts"] is None or last > dslot["last_ts"]):
            dslot["last_ts"] = last
        rec = by_dom.setdefault(domain, {"site": site, "n": 0, "last_ts": None, "who": {}})
        rec["n"] += n
        if last is not None and (rec["last_ts"] is None or last > rec["last_ts"]):
            rec["last_ts"] = last
        who = rec["who"].setdefault(client, {"n": 0, "last_ts": None, "mapped": mapped})
        who["n"] += n
        if last is not None and (who["last_ts"] is None or last > who["last_ts"]):
            who["last_ts"] = last

    clients = []
    for name, slot in per.items():
        doms = [{"domain": d, "site": v["site"], "n": v["n"], "last_ts": v["last_ts"]}
                for d, v in slot["domains"].items()]
        shown, truncated = _pick_rows(doms, DNS_DOMAINS_PER_CLIENT)
        last_vals = [d["last_ts"] for d in doms if d["last_ts"] is not None]
        clients.append({
            "client": name,
            "mapped": client_name_mapped(name),
            "ips": sorted(slot["ips"]),
            "total": sum(d["n"] for d in doms),
            "last_ts": max(last_vals) if last_vals else None,
            "domains_total": len(doms),
            "truncated": truncated,
            "domains": shown,
        })
    clients.sort(key=lambda c: (-c["total"], c["client"]))
    clients_total = len(clients)
    clients_out = clients[:DNS_CLIENT_CAP]

    domains = []
    for domain, rec in by_dom.items():
        who = [{"client": c, "n": v["n"], "last_ts": v["last_ts"], "mapped": v["mapped"]}
               for c, v in rec["who"].items()]
        who.sort(key=lambda w: (-w["n"], -(_ts(w["last_ts"]) or 0), w["client"]))
        domains.append({
            "domain": domain,
            "site": rec["site"],
            "n": rec["n"],
            "last_ts": rec["last_ts"],
            "clients_total": len(who),
            "clients": who[:DNS_WHO_CAP],
        })
    shown_d, domains_truncated = _pick_rows(domains, DNS_DOMAIN_CAP)
    return {
        "clients": clients_out,
        "clients_total": clients_total,
        "clients_truncated": clients_total > len(clients_out),
        "domains": shown_d,
        "domains_total": len(domains),
        "domains_truncated": domains_truncated,
        "unmapped_queries": unmapped,
    }


def server_names(store, cfg=None) -> list:
    if cfg is not None:
        return [s.name for s in cfg.servers]
    return [r[0] for r in store.db.execute("SELECT DISTINCT server FROM polls ORDER BY server")]


def _hosts(cfg) -> dict:
    return {s.name: s.host for s in cfg.servers} if cfg is not None else {}


def geoip_cache_path(cfg) -> Optional[str]:
    db = getattr(cfg, "db_path", "") or ""
    return os.path.join(os.path.dirname(os.path.abspath(db)), "geoip_cache.json") if db else None


def server_theme(cfg, name: str) -> dict:
    """Оформление вкладки: страна (вручную > по названию > GeoIP, если включён), флаг, героиня, цвета."""
    srv = next((s for s in (cfg.servers if cfg is not None else []) if s.name == name), None)
    geoip = bool(getattr(cfg, "geoip", False))
    return theme.theme_for(name, srv.host if srv else "", getattr(srv, "country", "") if srv else "",
                           geoip=geoip, cache_path=geoip_cache_path(cfg) if geoip else None)


def api_servers(store, cfg=None, now: Optional[float] = None) -> list:
    now = now or time.time()
    out = _api_servers(store, cfg, now)
    for s in out:
        s["theme"] = server_theme(cfg, s["name"])
    import cascade
    return cascade.annotate_servers(out, cfg)


_EXP_RANK = {"plain": 0, "headers": 1, "unknown": 2, "awg": 3, "protected": 4}
NAT_NOTE = (
    "Журнал DNS видит запросы уже после NAT: источники — 127.0.0.1 или адреса docker 172.x, "
    "а не туннельные IP клиентов. Unbound в amnezia-dns не знает, чей это пир, и сопоставление "
    "с allowed-ips не срабатывает. Конфиг VPN не меняется. При опросе только читается conntrack "
    "контейнера AmneziaWG: если там сейчас один туннельный адрес шлёт DNS, свежие строки с 172.x "
    "относятся к нему. Запросы с 127.0.0.1 — это сам контейнер, их к клиенту не приписываем."
)


def _exposure_summary(ifaces: dict) -> dict:
    items = [v for v in (ifaces or {}).values() if isinstance(v, dict) and v.get("exposure")]
    if not items:
        return {}
    best = min(items, key=lambda v: _EXP_RANK.get(v.get("exposure"), 9))
    return {"exposure": best.get("exposure"), "exposure_note": best.get("note")}


def db_row(row) -> dict:
    return dict(row) if row is not None else {}


def poll_view(row) -> dict:
    d = db_row(row)
    if not d:
        return {}
    return {
        "ssh_ok": d.get("ssh_ok"), "error": d.get("error"), "tcp_ms": d.get("tcp_ms"),
        "cpu": d.get("cpu_pct"), "mem": d.get("mem_pct"),
        "peers_online": d.get("peers_online"), "peers_total": d.get("peers_total"),
        "rx_bps": d.get("rx_bps"), "tx_bps": d.get("tx_bps"), "ts": d.get("ts"),
    }


def _api_servers(store, cfg, now: float) -> list:
    import poll_policy
    out, hosts = [], _hosts(cfg)
    for n in server_names(store, cfg):
        last = store.db.execute("SELECT * FROM polls WHERE server=? ORDER BY ts DESC LIMIT 1", (n,)).fetchone()
        blk = store.db.execute("SELECT ts, verdict FROM block_checks WHERE server=? ORDER BY ts DESC LIMIT 1",
                               (n,)).fetchone()
        block = {"verdict": blk["verdict"], "ts": blk["ts"]} if blk else None
        st = store.get_state(f"srv:{n}", {}) or {}
        exp = _exposure_summary(st.get("awg_ifaces") or {})
        if not last:
            out.append({"name": n, "host": hosts.get(n), "status": "nodata", "block": block, **exp})
            continue
        prev_ok = None
        if not last["ssh_ok"]:
            prev_ok = store.db.execute(
                "SELECT * FROM polls WHERE server=? AND ssh_ok=1 ORDER BY ts DESC LIMIT 1", (n,)).fetchone()
        shown = poll_policy.present_poll(poll_view(last), poll_view(prev_ok) if prev_ok else None)
        age_ts = shown["age_ts"] or last["ts"]
        out.append({
            "name": n, "host": hosts.get(n),
            "status": shown["status"],
            "age": round(now - age_ts), "tcp_ms": shown["tcp_ms"], "cpu": shown["cpu"],
            "mem": shown["mem"], "peers_online": shown["peers_online"], "peers_total": shown["peers_total"],
            "rx_bps": shown["rx_bps"], "tx_bps": shown["tx_bps"], "error": shown["error"],
            "stale": shown["stale"], "stale_error": shown["stale_error"],
            "block": block,
            **exp,
        })
    return out


def api_blocks(store, name: str, now: Optional[float] = None) -> dict:
    """Проверка блокировок: последний результат, история вердиктов, кулдаун. Только чтение базы."""
    return blockcheck.status_for(store, name, now)


def bucketize(points: list, start: float, end: float, buckets: int, how: str = "avg") -> list:
    """points: [(ts, value)] -> список длиной buckets (avg/sum/max), пустые корзины = None (sum -> 0)."""
    size = (end - start) / buckets
    acc = [[] for _ in range(buckets)]
    for ts, v in points:
        if v is None or ts < start or ts > end:
            continue
        i = min(buckets - 1, int((ts - start) / size))
        acc[i].append(v)
    res = []
    for a in acc:
        if how == "sum":
            res.append(sum(a))
        elif not a:
            res.append(None)
        elif how == "max":
            res.append(max(a))
        else:
            res.append(sum(a) / len(a))
    return res


def peer_deltas(rows: list) -> dict:
    """rows (отсортированы по pubkey, ts) -> pubkey -> список (ts, d_down, d_up, dt).
    down = то, что сервер ОТПРАВИЛ клиенту (tx сервера), up = получил от клиента (rx).
    Сброс счётчиков (перезапуск интерфейса) даёт отрицательную разницу — тогда берём новое значение."""
    res = defaultdict(list)
    prev = {}
    for r in rows:
        pk = r["pubkey"]
        if pk in prev:
            p = prev[pk]
            dt = r["ts"] - p["ts"]
            if dt > 0:
                dd = r["tx"] - p["tx"]
                du = r["rx"] - p["rx"]
                res[pk].append((r["ts"], dd if dd >= 0 else r["tx"], du if du >= 0 else r["rx"], dt))
        prev[pk] = r
    return res


# Блокировка «вскоре» после клиента — до 45 минут. Между редкими проверками смотрим не дальше 6 часов.
CORR_SOON_SEC = 45 * 60
CORR_MAX_GAP_SEC = 6 * 3600
DNS_BURST_GAP_SEC = 180
_BAD_VERDICTS = {"blocked_ru", "down"}
CORR_NOTE = (
    "Это подсказка, не доказательство. Вердикт — момент проверки, а не секунда, когда ТСПУ начал резать порт. "
    "Чем ближе отметка клиента к красной черте, тем он подозрительнее. Handshake есть у всех, кто был онлайн; "
    "DNS виден только если журнал включён. Jc и H1–H4 общие на интерфейс: у отдельного клиента awg show их не показывает, "
    "а чужие H1–H4 просто не дают установить сессию — это не отличить от выключенного устройства."
)


def _bursts(stamps: list, gap: float = DNS_BURST_GAP_SEC) -> list:
    stamps = sorted(t for t in stamps if t)
    if not stamps:
        return []
    start = prev = stamps[0]
    n = 1
    out = []
    for t in stamps[1:]:
        if t - prev <= gap:
            n += 1
            prev = t
        else:
            out.append((start, n))
            start = prev = t
            n = 1
    out.append((start, n))
    return out


def build_correlation(blocks, events, since: float, now: float) -> dict:
    """blocks: [{ts, verdict}] по времени. events: [{client, ts, kind}].

    Ухудшение вердикта (стало blocked_ru или down) сопоставляется с активностью
    в промежутке после предыдущей проверки, но не дальше 6 часов.
    """
    marks = []
    prev = prev_ts = None
    for b in sorted(blocks or [], key=lambda x: x["ts"]):
        verdict = b.get("verdict") or "unknown"
        worsened = verdict in _BAD_VERDICTS and prev not in _BAD_VERDICTS
        marks.append({"ts": float(b["ts"]), "verdict": verdict, "worsened": worsened,
                      "prev": prev, "prev_ts": prev_ts})
        prev, prev_ts = verdict, float(b["ts"])

    evs = [e for e in (events or []) if e.get("ts") and since <= float(e["ts"]) <= now and e.get("client")]
    matches = []
    for b in marks:
        if not b["worsened"]:
            continue
        lo = b["prev_ts"] if b["prev_ts"] is not None else b["ts"] - CORR_MAX_GAP_SEC
        lo = max(lo, b["ts"] - CORR_MAX_GAP_SEC)
        best = {}
        for e in evs:
            ts = float(e["ts"])
            if not (lo < ts <= b["ts"]):
                continue
            lag = b["ts"] - ts
            who = (e.get("server") or "", e["client"])
            cur = best.get(who)
            if cur is None or lag < cur["lag_sec"]:
                best[who] = {"client": e["client"], "server": e.get("server") or "", "kind": e["kind"],
                             "ts": ts, "lag_sec": round(lag), "soon": lag <= CORR_SOON_SEC}
        if b["ts"] < since:
            continue
        hits = sorted(best.values(), key=lambda h: (not h["soon"], h["lag_sec"], h["client"]))[:4]
        matches.append({"ts": b["ts"], "verdict": b["verdict"], "prev": b["prev"],
                        "gap_sec": None if b["prev_ts"] is None else round(b["ts"] - b["prev_ts"]),
                        "hits": hits})

    by_client = defaultdict(list)
    for e in evs:
        who = (e.get("server") or "", e["client"])
        by_client[who].append({"ts": float(e["ts"]), "kind": e["kind"]})
    hot = []
    for m in matches:
        for h in m["hits"]:
            who = (h.get("server") or "", h["client"])
            if who not in hot:
                hot.append(who)
    names = hot + [c for c in by_client if c not in hot]
    clients = []
    for server, name in names[:12]:
        marks_c = sorted(by_client[(server, name)], key=lambda x: x["ts"])[-40:]
        row = {"client": name, "marks": marks_c}
        if server:
            row["server"] = server
        clients.append(row)
    public_blocks = [{"ts": b["ts"], "verdict": b["verdict"], "worsened": b["worsened"]}
                     for b in marks if b["ts"] >= since]
    return {"since": since, "now": now, "soon_sec": CORR_SOON_SEC,
            "blocks": public_blocks, "clients": clients, "matches": matches, "note": CORR_NOTE}


def api_server(store, cfg, name: str, now: Optional[float] = None, hours: float = 24,
               buckets: int = 48, spark_points: int = 30) -> dict:
    now = now or time.time()
    since = now - hours * 3600
    db = store.db
    last = db.execute("SELECT * FROM polls WHERE server=? ORDER BY ts DESC LIMIT 1", (name,)).fetchone()
    if not last:
        return {"name": name, "status": "nodata", "users": [], "containers": [], "events": [],
                "series": None, "dns": {"status": "nodata", "note": DNS_NOTES["nodata"]}}
    polls = db.execute("SELECT * FROM polls WHERE server=? AND ts>=? ORDER BY ts", (name, since)).fetchall()
    total = len(polls)
    ok = sum(1 for p in polls if p["ssh_ok"])
    lats = [p["tcp_ms"] for p in polls if p["tcp_ms"] is not None]

    # --- текущее состояние берём из последнего успешного опроса
    last_ok = last if last["ssh_ok"] else db.execute(
        "SELECT * FROM polls WHERE server=? AND ssh_ok=1 ORDER BY ts DESC LIMIT 1", (name,)).fetchone()
    import poll_policy
    shown = poll_policy.present_poll(
        poll_view(last),
        poll_view(last_ok) if last_ok and not last["ssh_ok"] else None,
    )
    cur = {
        "status": shown["status"], "error": shown["error"], "age": round(now - (shown["age_ts"] or last["ts"])),
        "tcp_ms": shown["tcp_ms"], "ping_ms": last["ping_ms"] if last["ssh_ok"] else (last_ok["ping_ms"] if last_ok else None),
        "availability": round(100.0 * ok / total, 1) if total else None,
        "latency_avg": round(sum(lats) / len(lats), 1) if lats else None,
        "stale": shown["stale"], "stale_error": shown["stale_error"],
    }
    if last_ok:
        cur.update({"uptime_s": last_ok["uptime_s"], "load1": last_ok["load1"], "nproc": last_ok["nproc"],
                    "cpu": last_ok["cpu_pct"], "mem": last_ok["mem_pct"], "mem_used": last_ok["mem_used"],
                    "mem_total": last_ok["mem_total"], "rx_bps": shown["rx_bps"], "tx_bps": shown["tx_bps"]})
    ref_ts = last_ok["ts"] if last_ok else last["ts"]
    containers = [dict(name=c["name"], type=c["type"], up=bool(c["up"]), status=c["status"]) for c in db.execute(
        "SELECT * FROM containers WHERE server=? AND ts=? ORDER BY name", (name, ref_ts))]

    # --- ряды для графиков (48 корзин по 30 мин)
    dts = []
    for a, b in zip(polls, polls[1:]):
        dts.append((b["ts"], b["ts"] - a["ts"]))
    srv_down = [(p["ts"], (p["tx_bps"] or 0) * dt) for p, (_, dt) in zip(polls[1:], dts) if p["tx_bps"] is not None]
    srv_up = [(p["ts"], (p["rx_bps"] or 0) * dt) for p, (_, dt) in zip(polls[1:], dts) if p["rx_bps"] is not None]
    series = {
        "start": since, "end": now, "buckets": buckets,
        "cpu": bucketize([(p["ts"], p["cpu_pct"]) for p in polls], since, now, buckets),
        "mem": bucketize([(p["ts"], p["mem_pct"]) for p in polls], since, now, buckets),
        "online": bucketize([(p["ts"], p["peers_online"]) for p in polls], since, now, buckets, "max"),
        # ВНИМАНИЕ: счётчики сетевого интерфейса сервера, вкл. трафик к сайтам. ↓ = отдано сервером
        "down_bytes": bucketize(srv_down, since, now, buckets, "sum"),
        "up_bytes": bucketize(srv_up, since, now, buckets, "sum"),
        "avail": bucketize([(p["ts"], p["ssh_ok"]) for p in polls], since, now, buckets, "avg"),
    }

    # --- пользователи
    st = store.get_state(f"srv:{name}", {}) or {}
    ifaces = st.get("awg_ifaces") or {}
    rows = db.execute("SELECT * FROM peers WHERE server=? AND ts>=? ORDER BY pubkey, ts", (name, since)).fetchall()
    deltas = peer_deltas(rows)
    latest = {r["pubkey"]: r for r in db.execute("SELECT * FROM peers WHERE server=? AND ts=?", (name, ref_ts))}
    users = []
    for pk, r in latest.items():
        d = deltas.get(pk, [])
        rate_down = rate_up = 0.0
        if d and d[-1][0] == ref_ts and not cur.get("stale"):
            rate_down, rate_up = d[-1][1] / d[-1][3], d[-1][2] / d[-1][3]
        spark = [round((x[1] + x[2]) / x[3]) for x in d[-spark_points:]]
        users.append({
            "client": r["client"], "pubkey": pk[:10] + "…", "container": r["container"],
            "online": bool(r["online"]) and not cur.get("stale"),
            "handshake_age": (now - r["handshake"]) if r["handshake"] else None,
            "endpoint": r["endpoint"].rsplit(":", 1)[0] if r["endpoint"] else None,
            "rate_down": None if cur.get("stale") else rate_down,
            "rate_up": None if cur.get("stale") else rate_up, "spark": spark,
            "down_24h": sum(x[1] for x in d), "up_24h": sum(x[2] for x in d),
            "down_total": r["tx"], "up_total": r["rx"],
            "hourly": bucketize([(x[0], x[1] + x[2]) for x in d], since, now, 24, "sum"),
            "exposure": (ifaces.get(r["container"]) or {}).get("exposure"),
            "exposure_note": (ifaces.get(r["container"]) or {}).get("note"),
        })
    users.sort(key=lambda u: (not u["online"], -(u["down_24h"] + u["up_24h"])))
    tot_down = sum(u["down_24h"] for u in users)
    tot_up = sum(u["up_24h"] for u in users)

    # --- DNS
    dns_status = st.get("dns_status", "no_container")
    dns = {"status": dns_status, "note": st.get("dns_note") or DNS_NOTES.get(dns_status),
           "coverage_hours": None}
    if dns_status == "ok" or db.execute("SELECT 1 FROM dns WHERE server=? AND ts>=? LIMIT 1", (name, since)).fetchone():
        top = db.execute("SELECT site, COUNT(*) n FROM dns WHERE server=? AND ts>=? GROUP BY site "
                         "ORDER BY n DESC LIMIT 12", (name, since)).fetchall()
        per = defaultdict(list)
        for x in db.execute("SELECT client, site, COUNT(*) n FROM dns WHERE server=? AND ts>=? "
                            "GROUP BY client, site ORDER BY client, n DESC", (name, since)):
            if len(per[x["client"]]) < 8:
                per[x["client"]].append({"site": x["site"], "n": x["n"]})
        cnt = db.execute("SELECT COUNT(*) FROM dns WHERE server=? AND ts>=?", (name, since)).fetchone()[0]
        span = db.execute("SELECT MIN(ts) a, MAX(ts) b FROM dns WHERE server=? AND ts>=?",
                          (name, since)).fetchone()
        reach = (now - span["a"]) if span and span["a"] is not None else None
        coverage_hours = round(reach / 3600.0, 1) if reach is not None else None
        note = None
        if reach is not None and reach < 23 * 3600:
            note = ("Показаны фактические %.1f ч из 24. Более ранних записей в журнале сервера нет, "
                    "программа их не достраивает." % coverage_hours)
        groups = db.execute(
            "SELECT client, ip, domain, site, COUNT(*) n, MAX(ts) last_ts FROM dns "
            "WHERE server=? AND ts>=? GROUP BY client, ip, domain, site", (name, since))
        dns.update({"status": "ok", "note": note, "queries": cnt, "coverage_hours": coverage_hours,
                    "top": [{"site": x["site"], "n": x["n"]} for x in top],
                    "per_user": [{"client": k, "total": sum(i["n"] for i in v), "top": v} for k, v in per.items()]})
        dns["per_user"].sort(key=lambda u: -u["total"])
        dns.update(dns_activity_from_groups(groups))
        from amnezia_monitor import ip_is_nat
        ip_rows = db.execute(
            "SELECT ip, COUNT(*) n FROM dns WHERE server=? AND ts>=? GROUP BY ip", (name, since)).fetchall()
        nat_q = sum(int(r["n"] or 0) for r in ip_rows if ip_is_nat(r["ip"] or ""))
        all_q = sum(int(r["n"] or 0) for r in ip_rows)
        dns["nat_queries"] = nat_q
        dns["tunnel_queries"] = all_q - nat_q
        dns["nat_warn"] = nat_q > 0 and nat_q * 2 >= all_q
        if dns["nat_warn"]:
            dns["nat_note"] = NAT_NOTE
        for u in dns.get("clients") or []:
            ips = u.get("ips") or []
            u["nat"] = bool(ips) and all(ip_is_nat(i) for i in ips)
        flows = db.execute(
            "SELECT client, ip, SUM(flows) n, MAX(ts) last_ts FROM dns_flows "
            "WHERE server=? AND ts>=? GROUP BY client, ip ORDER BY n DESC LIMIT 12",
            (name, since)).fetchall()
        dns["conntrack"] = [{"client": f["client"], "ip": f["ip"], "n": int(f["n"] or 0),
                             "last_ts": f["last_ts"]} for f in flows]

    events = [{"ts": e["ts"], "kind": e["kind"], "message": e["message"]} for e in db.execute(
        "SELECT * FROM events WHERE server=? ORDER BY ts DESC LIMIT 25", (name,))]
    activity = []
    seen_hs = {}
    for p in rows:
        hs = p["handshake"] or 0
        if hs > 0 and seen_hs.get(p["pubkey"]) != hs and since <= hs <= now:
            activity.append({"client": p["client"], "ts": float(hs), "kind": "handshake"})
        seen_hs[p["pubkey"]] = hs
    for e in db.execute(
            "SELECT ts, subject FROM events WHERE server=? AND kind='client_connected' AND ts>=? ORDER BY ts",
            (name, since)):
        if e["subject"]:
            activity.append({"client": e["subject"], "ts": float(e["ts"]), "kind": "connect"})
    dns_by = defaultdict(list)
    for q in db.execute("SELECT client, ts FROM dns WHERE server=? AND ts>=? AND ts<=? ORDER BY client, ts",
                        (name, since, now)):
        if q["client"]:
            dns_by[q["client"]].append(q["ts"])
    for client, stamps in dns_by.items():
        for ts, _n in _bursts(stamps):
            activity.append({"client": client, "ts": float(ts), "kind": "dns"})
    import ru_traffic
    for q in db.execute(
            "SELECT client, domain, MAX(ts) last_ts FROM dns WHERE server=? AND ts>=? AND ts<=? "
            "GROUP BY client, domain", (name, since, now)):
        if q["client"] and q["last_ts"] and ru_traffic.domain_is_ru(q["domain"] or ""):
            activity.append({"client": q["client"], "ts": float(q["last_ts"]), "kind": "ru"})
    try:
        for row in db.execute(
                "SELECT client, MAX(ts) last_ts FROM ru_flows WHERE server=? AND ru=1 AND ts>=? AND ts<=? "
                "AND client!='' GROUP BY client", (name, since, now)):
            if row["last_ts"]:
                activity.append({"client": row["client"], "ts": float(row["last_ts"]), "kind": "ru"})
    except sqlite3.OperationalError:
        pass
    earlier = db.execute(
        "SELECT ts, verdict FROM block_checks WHERE server=? AND ts<? ORDER BY ts DESC LIMIT 1",
        (name, since)).fetchone()
    block_rows = ([{"ts": earlier["ts"], "verdict": earlier["verdict"]}] if earlier else [])
    block_rows += [{"ts": b["ts"], "verdict": b["verdict"]} for b in db.execute(
        "SELECT ts, verdict FROM block_checks WHERE server=? AND ts>=? AND ts<=? ORDER BY ts",
        (name, since, now))]
    correlation = build_correlation(block_rows, activity, since, now)
    exp_by_name = {u["client"]: u.get("exposure") for u in users}
    for c in correlation["clients"]:
        c["exposure"] = exp_by_name.get(c["client"])
    result = {"name": name, "host": _hosts(cfg).get(name), "now": now, "current": cur, "containers": containers,
            "series": series, "users": users, "totals": {"down_24h": tot_down, "up_24h": tot_up},
            "dns": dns, "events": events, "correlation": correlation}
    return _with_cascade_users(store, cfg, name, result)



def _with_cascade_users(store, cfg, name, result) -> dict:
    """На выходе: клиенты входа (через вход) вместо одного пира туннеля."""
    import cascade
    cas = getattr(cfg, "cascade", None) or cascade.empty()
    if not cas.enabled:
        return result
    roles = cascade.roles_for(cas)
    role = roles.get(name)
    if not role:
        return result
    result["cascade"] = {"role": role, "entry": cascade.entry_of(cas, name),
                         "exits": cascade.exits_of(cas, name) if role == "entry" else []}
    if role != "exit":
        return result
    entry = cascade.entry_of(cas, name)
    hosts = _hosts(cfg)
    entry_host = hosts.get(entry) or ""
    tunnels, other = [], []
    for u in result.get("users") or []:
        ep = u.get("endpoint") or ""
        if cascade.is_tunnel_peer({"endpoint": ep}, entry_host):
            u["tunnel"] = True
            if not str(u.get("client") or "").startswith("каскад"):
                u["client"] = "каскад: " + (entry or "")
            tunnels.append(u)
        else:
            other.append(u)
    via = []
    last = store.db.execute("SELECT MAX(ts) m FROM peers WHERE server=?", (entry,)).fetchone() if entry else None
    ts = last["m"] if last else None
    if ts:
        for r in store.db.execute(
            "SELECT * FROM peers WHERE server=? AND ts=? ORDER BY online DESC, client", (entry, ts)
        ):
            via.append({
                "client": r["client"], "pubkey": (r["pubkey"] or "")[:10] + "…",
                "container": r["container"], "online": bool(r["online"]),
                "handshake_age": None,
                "endpoint": None, "via_entry": entry, "tunnel": False,
                "rate_down": None, "rate_up": None, "spark": [],
                "down_24h": 0, "up_24h": 0,
                "down_total": r["tx"] or 0, "up_total": r["rx"] or 0,
                "hourly": [],
            })
    result["users"] = via + other + tunnels
    return result


def api_cascade(store, cfg=None, now: Optional[float] = None) -> dict:
    import cascade
    return cascade.api_cascade(store, cfg, now, theme_fn=server_theme)


def api_overview(store, cfg=None, now: Optional[float] = None, hours: float = 24) -> dict:
    """Сводка для главной: обфускация, шкала по всем серверам и DNS по клиентам."""
    from amnezia_monitor import ip_is_nat
    now = now or time.time()
    since = now - hours * 3600
    db = store.db
    names = server_names(store, cfg)
    servers = []
    activity = []
    blocks = []
    dns_off = []
    for name in names:
        st = store.get_state(f"srv:{name}", {}) or {}
        exp = _exposure_summary(st.get("awg_ifaces") or {})
        has_rows = db.execute(
            "SELECT 1 FROM dns WHERE server=? AND ts>=? LIMIT 1", (name, since)).fetchone()
        status = "ok" if has_rows else (st.get("dns_status") or "no_container")
        servers.append({"name": name, "dns_status": status, **exp})
        if not has_rows and status in ("no_log", "no_container", "empty", "nodata"):
            dns_off.append({"name": name, "status": status})
    seen = {}
    for p in db.execute(
            "SELECT server, pubkey, client, handshake FROM peers WHERE ts>=? ORDER BY server, pubkey, ts",
            (since,)):
        hs = p["handshake"] or 0
        key = (p["server"], p["pubkey"])
        if hs > 0 and seen.get(key) != hs and since <= hs <= now:
            activity.append({"server": p["server"], "client": p["client"], "ts": float(hs), "kind": "handshake"})
        seen[key] = hs
    for e in db.execute(
            "SELECT ts, server, subject FROM events WHERE kind='client_connected' AND ts>=? AND ts<=?",
            (since, now)):
        if e["subject"]:
            activity.append({"server": e["server"], "client": e["subject"], "ts": float(e["ts"]), "kind": "connect"})
    dns_by = defaultdict(list)
    nat_q = tunnel_q = 0
    per = defaultdict(lambda: {"n": 0, "last_ts": None, "nat_n": 0, "domains": {}})
    for row in db.execute(
            "SELECT server, client, ip, domain, COUNT(*) n, MAX(ts) last_ts FROM dns "
            "WHERE ts>=? AND ts<=? GROUP BY server, client, ip, domain", (since, now)):
        n = int(row["n"] or 0)
        nat = ip_is_nat(row["ip"] or "")
        if nat:
            nat_q += n
        else:
            tunnel_q += n
        key = (row["server"], row["client"] or "")
        slot = per[key]
        slot["n"] += n
        slot["nat_n"] += n if nat else 0
        last = row["last_ts"]
        if last is not None and (slot["last_ts"] is None or last > slot["last_ts"]):
            slot["last_ts"] = last
        dom = slot["domains"].setdefault(row["domain"], {"n": 0, "last_ts": None})
        dom["n"] += n
        if last is not None and (dom["last_ts"] is None or last > dom["last_ts"]):
            dom["last_ts"] = last
        if row["client"] and row["last_ts"]:
            dns_by[(row["server"], row["client"])].append(float(row["last_ts"]))
    for (server, client), stamps in dns_by.items():
        for ts, _n in _bursts(stamps):
            activity.append({"server": server, "client": client, "ts": ts, "kind": "dns"})
    import ru_traffic
    ru_clients = {}
    ru_errors = []
    for name in names:
        st_ru = store.get_state(f"srv:{name}", {}) or {}
        if st_ru.get("ru_note") or st_ru.get("ru_error") or st_ru.get("ru_install"):
            ru_errors.append({
                "server": name,
                "error": st_ru.get("ru_error"),
                "note": st_ru.get("ru_note"),
                "method": st_ru.get("ru_method") or "",
                "install": bool(st_ru.get("ru_install")),
            })
    try:
        flow_rows = list(db.execute(
            "SELECT server, client, dst, dport, SUM(bytes) b, COUNT(*) n, MAX(ts) last_ts, SUM(ru) ru_n "
            "FROM ru_flows WHERE ts>=? AND ts<=? GROUP BY server, client, dst, dport", (since, now)))
    except sqlite3.OperationalError:
        flow_rows = []
    for row in flow_rows:
        key = (row["server"], row["client"] or "")
        slot = ru_clients.setdefault(key, {"flows": 0, "ru_flows": 0, "bytes": 0, "ru_bytes": 0,
                                           "last_ts": None, "top": {}})
        n = int(row["n"] or 0)
        slot["flows"] += n
        last = row["last_ts"]
        if last is not None and (slot["last_ts"] is None or last > slot["last_ts"]):
            slot["last_ts"] = last
        if int(row["ru_n"] or 0):
            slot["ru_flows"] += n
            slot["ru_bytes"] += int(row["b"] or 0)
            label = "%s:%s" % (row["dst"], row["dport"])
            top = slot["top"].setdefault(label, {"n": 0, "last_ts": None, "kind": "net"})
            top["n"] += n
            if last is not None and (top["last_ts"] is None or last > top["last_ts"]):
                top["last_ts"] = last
            if row["client"] and last:
                activity.append({"server": row["server"], "client": row["client"], "ts": float(last), "kind": "ru"})
    for (server, client), slot in per.items():
        for domain, info in slot["domains"].items():
            if not ru_traffic.domain_is_ru(domain):
                continue
            key = (server, client)
            bucket = ru_clients.setdefault(key, {"flows": 0, "ru_flows": 0, "bytes": 0, "ru_bytes": 0,
                                                 "last_ts": info["last_ts"], "top": {}})
            top = bucket["top"].setdefault(domain, {"n": 0, "last_ts": None, "kind": "dns"})
            top["n"] += info["n"]
            if info["last_ts"] and (top["last_ts"] is None or info["last_ts"] > top["last_ts"]):
                top["last_ts"] = info["last_ts"]
            bucket["ru_flows"] += info["n"]
            if info["last_ts"] and client:
                activity.append({"server": server, "client": client, "ts": float(info["last_ts"]), "kind": "ru"})
    for b in db.execute(
            "SELECT ts, server, verdict FROM block_checks WHERE ts>=? AND ts<=? ORDER BY server, ts",
            (since, now)):
        blocks.append({"ts": b["ts"], "verdict": b["verdict"], "server": b["server"]})
    by_blocks, by_events = defaultdict(list), defaultdict(list)
    for b in blocks:
        by_blocks[b["server"]].append(b)
    for e in activity:
        by_events[e["server"]].append(e)
    merged_blocks, merged_clients, merged_matches = [], [], []
    for name in names:
        part = build_correlation(by_blocks.get(name) or [], by_events.get(name) or [], since, now)
        for b in part["blocks"]:
            b["server"] = name
            merged_blocks.append(b)
        for c in part["clients"]:
            c["server"] = name
            merged_clients.append(c)
        for m in part["matches"]:
            m["server"] = name
            merged_matches.append(m)
    correlation = {"since": since, "now": now, "soon_sec": CORR_SOON_SEC, "note": CORR_NOTE,
                   "blocks": merged_blocks, "clients": merged_clients[:12], "matches": merged_matches}
    clients = []
    for (server, client), slot in per.items():
        domains = [{"domain": d, "n": v["n"], "last_ts": v["last_ts"]} for d, v in slot["domains"].items()]
        domains.sort(key=lambda x: (-x["n"], -(x["last_ts"] or 0)))
        clients.append({
            "server": server, "client": client, "total": slot["n"], "last_ts": slot["last_ts"],
            "nat": slot["nat_n"] * 2 >= slot["n"] and slot["nat_n"] > 0,
            "top": domains[:5],
        })
    clients.sort(key=lambda c: -c["total"])
    flows = [{"server": f["server"], "client": f["client"], "n": int(f["n"] or 0), "last_ts": f["last_ts"]}
             for f in db.execute(
                 "SELECT server, client, SUM(flows) n, MAX(ts) last_ts FROM dns_flows "
                 "WHERE ts>=? GROUP BY server, client ORDER BY n DESC LIMIT 20", (since,))]
    nat_warn = nat_q > 0 and nat_q * 2 >= (nat_q + tunnel_q)
    ru_list = ru_traffic.load_ripe(
        (str(__import__("pathlib").Path(store.path).parent / "ru-delegated.txt")
         if getattr(store, "path", None) and store.path != ":memory:" else None))
    ru_out = []
    for (server, client), slot in ru_clients.items():
        top = [{"label": k, "n": v["n"], "last_ts": v["last_ts"], "kind": v["kind"]}
               for k, v in slot["top"].items()]
        top.sort(key=lambda x: -x["n"])
        total = slot["flows"] or slot["ru_flows"] or 1
        ru_out.append({
            "server": server, "client": client, "flows": slot["flows"], "ru_flows": slot["ru_flows"],
            "ru_bytes": slot["ru_bytes"], "last_ts": slot["last_ts"],
            "share": round(100.0 * slot["ru_flows"] / total, 1) if slot["flows"] else None,
            "top": top[:5], "suspect": slot["ru_flows"] > 0,
        })
    ru_out.sort(key=lambda c: (-c["ru_flows"], c["client"]))
    import best_server
    advice_rows = []
    for s in _api_servers(store, cfg, now):
        advice_rows.append({
            "name": s.get("name"), "status": s.get("status"),
            "verdict": (s.get("block") or {}).get("verdict") if isinstance(s.get("block"), dict) else None,
            "tcp_ms": s.get("tcp_ms"), "cpu": s.get("cpu"), "mem": s.get("mem"),
        })
    return {
        "now": now, "since": since,
        "servers": servers,
        "correlation": correlation,
        "dns": {
            "off": dns_off,
            "nat_queries": nat_q,
            "tunnel_queries": tunnel_q,
            "nat_warn": nat_warn,
            "nat_note": NAT_NOTE if nat_warn else None,
            "conntrack": flows,
            "clients": clients[:40],
        },
        "ru": {
            "enabled": bool(getattr(cfg, "ru_watch", False)),
            "list_ready": bool(ru_list.nets),
            "list_networks": len(ru_list.nets),
            "note": ru_traffic.HINT,
            "errors": ru_errors,
            "clients": ru_out[:30],
        },
        "best": best_server.recommend(advice_rows),
    }


def api_snapshot(store, cfg=None, now: Optional[float] = None) -> dict:
    """Всё сразу — для статического HTML."""
    now = now or time.time()
    return {"servers": api_servers(store, cfg, now),
            "details": {n: api_server(store, cfg, n, now) for n in server_names(store, cfg)},
            "blocks": {n: api_blocks(store, n, now) for n in server_names(store, cfg)},
            "cascade": api_cascade(store, cfg, now),
            "generated": now}
