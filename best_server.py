# -*- coding: utf-8 -*-
"""Какой сервер сейчас лучше показать на вкладке «Все серверы». Никуда не ходит."""
from __future__ import annotations


def _load(cpu, mem):
    vals = []
    for v in (cpu, mem):
        if v is None:
            continue
        try:
            vals.append(float(v))
        except (TypeError, ValueError):
            continue
    return max(vals) if vals else None


def recommend(rows) -> dict | None:
    """Пропускает выключенные и заблокированные. Сначала меньше задержка, потом меньше нагрузка."""
    ranked = []
    for row in rows or []:
        status = (row.get("status") or "").lower()
        if status not in ("up", "ok"):
            continue
        verdict = (row.get("verdict") or (row.get("block") or {}).get("verdict") or "") or None
        if verdict in ("blocked_ru", "down"):
            continue
        lat = row.get("latency_ms", row.get("tcp_ms"))
        try:
            lat_v = float(lat) if lat is not None else None
        except (TypeError, ValueError):
            lat_v = None
        load = _load(row.get("cpu"), row.get("mem"))
        ranked.append((
            lat_v is None,
            lat_v if lat_v is not None else 1e12,
            load if load is not None else 101.0,
            0 if verdict == "ok" else 1,
            row.get("name") or "",
            row,
            load,
            lat_v,
            verdict,
        ))
    if not ranked:
        return None
    ranked.sort(key=lambda x: x[:5])
    _, _, _, _, name, _row, load, lat_v, verdict = ranked[0]
    block = "без блокировок" if verdict in (None, "", "ok", "unknown", "unverifiable") else "блокировка неясна"
    ms = "—" if lat_v is None else f"{lat_v:.0f} мс"
    load_s = "—" if load is None else f"{load:.0f}%"
    return {
        "name": name,
        "text": f"Лучший сейчас: {name} · {ms} · нагрузка {load_s} · {block}",
    }
