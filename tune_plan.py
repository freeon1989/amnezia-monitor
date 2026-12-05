# -*- coding: utf-8 -*-
"""План донастройки. Сам ничего не выполняет: вызывающий код решает, что запускать.

Повторный запуск пропускает уже сделанное. Конфиг VPN, ключи и NAT сюда не входят.
"""
from __future__ import annotations

TITLES = {
    "dns": "Включить журнал DNS",
    "conntrack": "Установить conntrack на хост",
    "watch": "Включить снимки соединений",
    "ru_list": "Скачать или обновить список сетей РФ",
    "blocks": "Включить фоновые проверки блокировок",
}


def _item(item_id: str, needed: bool, detail: str) -> dict:
    return {"id": item_id, "title": TITLES[item_id], "needed": bool(needed), "detail": detail}


def server_plan(name: str, reachable: bool, dns_on: bool, conntrack_ok: bool,
                conntrack_missing: bool, error: str = "") -> dict:
    if not reachable:
        return {"name": name, "reachable": False, "error": error or "сервер сейчас недоступен", "items": []}
    return {
        "name": name,
        "reachable": True,
        "error": error,
        "items": [
            _item("dns", not dns_on, "журнал уже ведётся" if dns_on else "журнал выключен"),
            _item("conntrack", (not conntrack_ok) and conntrack_missing,
                  "conntrack на хосте отвечает" if conntrack_ok else (
                      "команды conntrack нет" if conntrack_missing else "прочитать не удалось")),
        ],
    }


def global_plan(watch_on: bool, list_ready: bool, list_networks: int, blocks_on: bool) -> list:
    return [
        _item("watch", not watch_on, "снимки уже включены" if watch_on else "снимки выключены"),
        _item("ru_list", not list_ready,
              ("уже %s сетей" % list_networks) if list_ready else "список не загружен"),
        _item("blocks", not blocks_on,
              "фоновая проверка уже включена" if blocks_on else "фоновая проверка выключена"),
    ]


def facts_to_plan(rows: list, watch_on: bool, list_ready: bool, list_networks: int, blocks_on: bool) -> dict:
    return {
        "servers": [server_plan(r["name"], r["reachable"], r["dns_on"], r["conntrack_ok"],
                                r["conntrack_missing"], r.get("error") or "") for r in rows],
        "global": global_plan(watch_on, list_ready, list_networks, blocks_on),
    }


def steps_from_choice(plan: dict, server_checks: dict, global_checks) -> list:
    """В шаги попадают только отмеченные пункты. Нужность пересчитывается из плана, не из браузера."""
    steps = []
    chosen_g = set(global_checks or [])
    for srv in plan.get("servers") or []:
        chosen = set((server_checks or {}).get(srv["name"]) or [])
        for item in srv.get("items") or []:
            if item["id"] not in chosen:
                continue
            steps.append(dict(item, server=srv["name"], scope="server"))
    for item in plan.get("global") or []:
        if item["id"] not in chosen_g:
            continue
        steps.append(dict(item, server="", scope="global"))
    return steps


def execute(steps: list, action, log) -> list:
    """action(step) выполняет пункт. Уже настроенное не вызывается, кроме обновления списка сетей."""
    results = []
    for step in steps:
        title = step["title"]
        server = step.get("server") or ""
        if not step.get("needed") and step["id"] != "ru_list":
            results.append(dict(step, status="skip", error=None))
            log(server, "Донастройка «%s»: уже настроено, пропуск." % title)
            continue
        if step["id"] == "ru_list" and not step.get("needed"):
            # отмеченное обновление списка — то же скачивание, оно идемпотентно
            pass
        try:
            action(step)
        except Exception as e:
            err = str(e)[:300] or type(e).__name__
            results.append(dict(step, status="error", error=err))
            log(server, "Донастройка «%s»: ошибка (%s)." % (title, err))
            continue
        results.append(dict(step, status="ok", error=None))
        log(server, "Донастройка «%s»: готово." % title)
    return results
