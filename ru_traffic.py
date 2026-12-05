# -*- coding: utf-8 -*-
"""Российский трафик: домены и сети РФ. Список RIPE качается только по кнопке и лежит локально.

На сервер ничего не отправляется. В файл кеша попадают только публичные сети из delegated-списка.
"""
from __future__ import annotations

import ipaddress
import urllib.request
from pathlib import Path

RIPE_URL = "https://ftp.ripe.net/ripe/stats/delegated-ripencc-latest"
# Известные публичные сервисы. Не персональные домены.
RU_LABELS = (
    "vk.com", "vk.ru", "ok.ru", "mail.ru", "yandex.ru", "ya.ru", "dzen.ru",
    "sberbank.ru", "sber.ru", "tinkoff.ru", "gosuslugi.ru", "nalog.ru",
    "wildberries.ru", "ozon.ru", "avito.ru", "rutube.ru", "kinopoisk.ru",
    "max.ru", "ivi.ru", "mos.ru",
)
RU_SUFFIXES = (".ru", ".su", ".рф", ".xn--p1ai")
HINT = (
    "Российские приложения на полном туннеле ходят в банки, маркеты, VK, Яндекс и госуслуги "
    "через адрес сервера. Если блокировка появляется вскоре после такого трафика, имеет смысл "
    "пустить домены .ru и эти приложения мимо VPN, а остальное оставить в туннеле. "
    "Это наблюдение, не доказательство."
)


def domain_is_ru(domain: str) -> bool:
    d = (domain or "").strip().lower().rstrip(".")
    if not d or "." not in d:
        return False
    if any(d.endswith(s) for s in RU_SUFFIXES):
        return True
    return any(d == label or d.endswith("." + label) for label in RU_LABELS)


def _ip4(text: str) -> int:
    return int(ipaddress.IPv4Address(text))


def parse_ripe_delegated(text: str) -> list:
    """Строки delegated-ripencc: registry|CC|ipv4|start|count|date|status. Только RU allocated/assigned."""
    nets = []
    for line in (text or "").splitlines():
        if not line or line.startswith("#"):
            continue
        p = line.split("|")
        if len(p) < 7 or p[1] != "RU" or p[2] != "ipv4":
            continue
        if p[6] not in ("allocated", "assigned"):
            continue
        try:
            start = _ip4(p[3])
            count = int(p[4])
        except (ValueError, ipaddress.AddressValueError):
            continue
        if count <= 0 or count > (1 << 24):
            continue
        nets.append((start, start + count - 1))
    nets.sort()
    merged = []
    for start, end in nets:
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return merged


class RuNets:
    def __init__(self, nets: list):
        self.nets = nets

    def contains(self, ip: str) -> bool:
        try:
            n = _ip4((ip or "").strip())
        except (ValueError, ipaddress.AddressValueError):
            return False
        lo, hi = 0, len(self.nets) - 1
        while lo <= hi:
            mid = (lo + hi) // 2
            a, b = self.nets[mid]
            if n < a:
                hi = mid - 1
            elif n > b:
                lo = mid + 1
            else:
                return True
        return False


def load_ripe(path) -> RuNets:
    p = Path(path) if path else None
    if not p or not p.is_file():
        return RuNets([])
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return RuNets([])
    return RuNets(parse_ripe_delegated(text))


def download_ripe(path) -> int:
    """Скачивает публичный список RIPE. Вызывается только кнопкой. Пользовательские данные не уходят."""
    req = urllib.request.Request(RIPE_URL, headers={"User-Agent": "AmneziaMonitor"})
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = resp.read(20 * 1024 * 1024 + 1)
    if len(data) > 20 * 1024 * 1024:
        raise ValueError("список RIPE слишком большой")
    text = data.decode("utf-8", "replace")
    nets = parse_ripe_delegated(text)
    if len(nets) < 10:
        raise ValueError("в ответе RIPE слишком мало сетей RU")
    dest = Path(path)
    dest.parent.mkdir(parents=True, exist_ok=True)
    dest.write_text(text, encoding="utf-8")
    return len(nets)
