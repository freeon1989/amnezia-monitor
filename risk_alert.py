# -*- coding: utf-8 -*-
"""Предупреждение о риске бана до блокировки. Само ничего не включает и на сервер не пишет.

Событие — только если сервер не в РФ и доля российского трафика выше порога
или в запросах есть известный рискованный домен. Повтор того же клиента глушится.
"""
from __future__ import annotations

HIGH_RISK = (
    "sberbank.ru", "sber.ru", "tbank.ru", "tinkoff.ru", "vtb.ru", "alfabank.ru",
    "oneme.ru", "max.ru", "gosuslugi.ru", "nalog.gov.ru", "nalog.ru", "mts.ru",
)
NAMES = {
    "sberbank": "Сбер", "sber": "Сбер", "tbank": "Т-Банк", "tinkoff": "Т-Банк",
    "vtb": "ВТБ", "alfabank": "Альфа", "oneme": "MAX", "max": "MAX",
    "gosuslugi": "Госуслуги", "nalog": "Налоги", "mts": "МТС",
}
DEFAULT_SHARE = 20.0
COOLDOWN_SEC = 6 * 3600


def root_domain(domain: str) -> str:
    d = (domain or "").strip().lower().rstrip(".")
    parts = [p for p in d.split(".") if p]
    if len(parts) >= 2:
        return ".".join(parts[-2:])
    return d


def high_risk_names(domains) -> list:
    found = []
    for raw in domains or []:
        d = (raw or "").strip().lower().rstrip(".")
        root = root_domain(d)
        for label in HIGH_RISK:
            if d == label or d.endswith("." + label) or root == label:
                name = NAMES.get(label.split(".")[0], label)
                if name not in found:
                    found.append(name)
                break
    return found


def ru_domain_lines(domains) -> list:
    """Корневые домены .ru/.рф/.su и известные сервисы, без повторов, для вставки в исключения."""
    out = []
    for raw in domains or []:
        d = root_domain(raw)
        if not d or "." not in d:
            continue
        if d.endswith((".ru", ".su", ".рф", ".xn--p1ai")) or any(
            d == label or d.endswith("." + label) for label in HIGH_RISK
        ):
            if d not in out:
                out.append(d)
    return out


def assess(client: str, country: str, ru_count: int, total: int, domains, threshold: float = DEFAULT_SHARE):
    if (country or "").strip().lower() == "ru":
        return None
    name = (client or "").strip()
    if not name or name in ("127.0.0.1", "::1"):
        return None
    hits = high_risk_names(domains)
    share = (100.0 * ru_count / total) if total > 0 and ru_count > 0 else None
    over = share is not None and share + 1e-9 >= float(threshold)
    if not over and not hits:
        return None
    bits = []
    if over:
        bits.append(f"{share:.0f}% РФ-трафика")
    if hits:
        bits.append("(" + ", ".join(hits) + ")")
    reason = " ".join(bits)
    return {"client": name, "share": None if share is None else round(share, 1), "hits": hits, "reason": reason}


def allow_event(last_ts, now: float, cooldown: float = COOLDOWN_SEC) -> bool:
    if last_ts is None:
        return True
    try:
        prev = float(last_ts)
    except (TypeError, ValueError):
        return True
    return now - prev >= cooldown


def message(server: str, hit: dict) -> str:
    return f"Клиент {hit['client']} на {server}: {hit['reason']}"


def pending(store, server: str, country: str, ts: float, buckets: dict, threshold: float) -> list:
    """Список (клиент, текст). Повтор того же клиента раньше кулдауна пропускается."""
    state = store.get_state("ru_risk", {}) or {}
    if not isinstance(state, dict):
        state = {}
    out = []
    changed = False
    for client, slot in (buckets or {}).items():
        hit = assess(client, country, int(slot.get("ru") or 0), int(slot.get("n") or 0),
                     slot.get("doms") or [], threshold)
        if not hit:
            continue
        key = server + "\n" + hit["client"]
        if not allow_event(state.get(key), ts):
            continue
        state[key] = ts
        changed = True
        out.append((hit["client"], message(server, hit)))
    if changed:
        if len(state) > 200:
            state = dict(sorted(state.items(), key=lambda kv: float(kv[1] or 0))[-200:])
        store.set_state("ru_risk", state)
    return out
