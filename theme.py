# -*- coding: utf-8 -*-
"""Оформление панели «Neon Latex»: страна сервера -> флаг, героиня и акцентные цвета.

Страна определяется так (первое найденное):
  1) поле ``country`` сервера (выбирается в настройках, «Страна»);
  2) слова в названии сервера (RU/EN/транслит: «Svecia», «Вена», «Kazahi», «Питер», «Frankfurt»…);
  3) GeoIP по IP-адресу (ip-api.com) — только если включено в настройках, по умолчанию выключено.
     Сервису уходит только IP-адрес; ответ кэшируется на 30 дней, запрос идёт в фоне и не тормозит панель;
  4) иначе — общая тема «Amnezia».
Флаги: flag-icons (MIT), лежат в theme_assets/flags. Героини: theme_assets/heroines/*.webp,
фоны городов страны: theme_assets/backgrounds/bg_<key>.webp (1920x1080).
"""
from __future__ import annotations

import ipaddress
import json
import logging
import os
import re
import sys
import threading
import time
import urllib.request
from pathlib import Path
from typing import Optional

log = logging.getLogger("amnezia_monitor.theme")

_BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
ASSETS_DIR = _BASE / "theme_assets"
ASSET_RE = re.compile(r"^/theme/(heroines|flags|backgrounds)/([a-z0-9_]{1,40})\.(webp|svg)$")
CONTENT_TYPES = {"webp": "image/webp", "svg": "image/svg+xml"}

# Код страны -> (название, акцент, второй акцент, свечение)
THEMES = {
    "default": ("Amnezia", "#a855f7", "#22d3ee", "rgba(168,85,247,.55)"),
    "se": ("Швеция", "#1e8fe0", "#fecc02", "rgba(30,143,224,.55)"),
    "us": ("США", "#5b6cff", "#ff4d5e", "rgba(91,108,255,.55)"),
    "at": ("Австрия", "#ef3346", "#ffffff", "rgba(239,51,70,.5)"),
    "kz": ("Казахстан", "#00c2e0", "#fec50c", "rgba(0,194,224,.55)"),
    "nl": ("Нидерланды", "#ff7f00", "#3a6fd8", "rgba(255,127,0,.5)"),
    "ru": ("Россия", "#2f6bff", "#ff4b3e", "rgba(47,107,255,.55)"),
    "pl": ("Польша", "#e8213f", "#ffffff", "rgba(232,33,63,.5)"),
    "de": ("Германия", "#ff2a2a", "#ffce00", "rgba(255,206,0,.45)"),
    "fr": ("Франция", "#2f6fe0", "#ef4135", "rgba(47,111,224,.55)"),
    "gb": ("Великобритания", "#3a5bd9", "#e0263f", "rgba(58,91,217,.55)"),
    "fi": ("Финляндия", "#3c7ff0", "#e8f1ff", "rgba(60,127,240,.5)"),
    "in": ("Индия", "#ff9933", "#1fae3a", "rgba(255,153,51,.5)"),
    "il": ("Израиль", "#2f63e8", "#e8f0ff", "rgba(47,99,232,.55)"),
    "hk": ("Гонконг", "#e8301a", "#ffffff", "rgba(232,48,26,.55)"),
    "gl": ("Гренландия", "#e8364a", "#ffffff", "rgba(232,54,74,0.5)"),
    "dk": ("Дания", "#e8304a", "#ffffff", "rgba(232,48,74,0.5)"),
    "no": ("Норвегия", "#e8304a", "#3a6be8", "rgba(232,48,74,0.5)"),
    "ee": ("Эстония", "#2f8fff", "#e8f0ff", "rgba(47,143,255,0.5)"),
    "be": ("Бельгия", "#ffd90c", "#ef3340", "rgba(255,217,12,0.5)"),
    "ie": ("Ирландия", "#22c066", "#ff8a3d", "rgba(34,192,102,0.5)"),
    "lu": ("Люксембург", "#00a3e0", "#ef3340", "rgba(0,163,224,0.5)"),
    "ch": ("Швейцария", "#ff2a2a", "#ffffff", "rgba(255,42,42,0.5)"),
    "bg": ("Болгария", "#00b070", "#e8364a", "rgba(0,176,112,0.5)"),
    "hu": ("Венгрия", "#e8364a", "#2fbf6a", "rgba(232,54,74,0.5)"),
    "md": ("Молдова", "#2f6be8", "#ffd200", "rgba(47,107,232,0.5)"),
    "ro": ("Румыния", "#2f5be8", "#fcd116", "rgba(47,91,232,0.5)"),
    "sk": ("Словакия", "#2f5be8", "#ee1c25", "rgba(47,91,232,0.5)"),
    "ua": ("Украина", "#2f7bff", "#ffd500", "rgba(47,123,255,0.5)"),
    "cz": ("Чехия", "#2f6be8", "#e8364a", "rgba(47,107,232,0.5)"),
    "al": ("Албания", "#e41e20", "#ffd23f", "rgba(228,30,32,0.5)"),
    "gr": ("Греция", "#2f7bff", "#ffffff", "rgba(47,123,255,0.5)"),
    "es": ("Испания", "#ef2a39", "#ffc400", "rgba(239,42,57,0.5)"),
    "it": ("Италия", "#22b860", "#ef3340", "rgba(34,184,96,0.5)"),
    "cy": ("Кипр", "#e8932a", "#2fae5a", "rgba(232,147,42,0.5)"),
    "pt": ("Португалия", "#22b050", "#ef3340", "rgba(34,176,80,0.5)"),
    "rs": ("Сербия", "#e8364a", "#2f6be8", "rgba(232,54,74,0.5)"),
    "si": ("Словения", "#2f6be8", "#e8364a", "rgba(47,107,232,0.5)"),
    "hr": ("Хорватия", "#e8364a", "#2f6be8", "rgba(232,54,74,0.5)"),
    "az": ("Азербайджан", "#00b5e2", "#2fbf5f", "rgba(0,181,226,0.5)"),
    "ge": ("Грузия", "#ff2a3a", "#ffffff", "rgba(255,42,58,0.5)"),
    "ae": ("ОАЭ", "#22b860", "#ef3340", "rgba(34,184,96,0.5)"),
    "tr": ("Турция", "#e8303a", "#ffffff", "rgba(232,48,58,0.5)"),
    "uz": ("Узбекистан", "#1eb5e8", "#2fbf5f", "rgba(30,181,232,0.5)"),
    "kr": ("Южная Корея", "#2f5be8", "#e8364a", "rgba(47,91,232,0.5)"),
    "jp": ("Япония", "#ff2a4a", "#ffffff", "rgba(255,42,74,0.5)"),
    "vn": ("Вьетнам", "#ff2a2a", "#ffdd00", "rgba(255,42,42,0.5)"),
    "id": ("Индонезия", "#ff2a3a", "#ffffff", "rgba(255,42,58,0.5)"),
    "my": ("Малайзия", "#2f5be8", "#ffcc00", "rgba(47,91,232,0.5)"),
    "sg": ("Сингапур", "#ef3340", "#ffffff", "rgba(239,51,64,0.5)"),
    "th": ("Таиланд", "#ef3340", "#3a5bd9", "rgba(239,51,64,0.5)"),
    "ph": ("Филиппины", "#2f5be8", "#fcd116", "rgba(47,91,232,0.5)"),
    "ar": ("Аргентина", "#74acdf", "#f6b40e", "rgba(116,172,223,0.5)"),
    "br": ("Бразилия", "#22c060", "#ffdf00", "rgba(34,192,96,0.5)"),
    "ca": ("Канада", "#ff2a2a", "#ffffff", "rgba(255,42,42,0.5)"),
    "co": ("Колумбия", "#fcd116", "#2f5be8", "rgba(252,209,22,0.5)"),
    "mx": ("Мексика", "#22b060", "#e8364a", "rgba(34,176,96,0.5)"),
    "pe": ("Перу", "#e8304a", "#ffffff", "rgba(232,48,74,0.5)"),
    "cl": ("Чили", "#2f5be8", "#e8364a", "rgba(47,91,232,0.5)"),
    "eg": ("Египет", "#e8364a", "#ffd24a", "rgba(232,54,74,0.5)"),
    "ng": ("Нигерия", "#22c060", "#ffffff", "rgba(34,192,96,0.5)"),
    "za": ("ЮАР", "#22b060", "#ffb612", "rgba(34,176,96,0.5)"),
    "au": ("Австралия", "#2f5be8", "#e8364a", "rgba(47,91,232,0.5)"),
    "nz": ("Новая Зеландия", "#2f5be8", "#e8364a", "rgba(47,91,232,0.5)"),
}

# Английские названия — поиск в «Галерее девушек» (русское имя, English, код ISO).
EN_NAMES = {
    "default": "Amnezia",
    "se": "Sweden",
    "us": "United States",
    "at": "Austria",
    "kz": "Kazakhstan",
    "nl": "Netherlands",
    "ru": "Russia",
    "pl": "Poland",
    "de": "Germany",
    "fr": "France",
    "gb": "United Kingdom",
    "fi": "Finland",
    "in": "India",
    "il": "Israel",
    "hk": "Hong Kong",
    "gl": "Greenland",
    "dk": "Denmark",
    "no": "Norway",
    "ee": "Estonia",
    "be": "Belgium",
    "ie": "Ireland",
    "lu": "Luxembourg",
    "ch": "Switzerland",
    "bg": "Bulgaria",
    "hu": "Hungary",
    "md": "Moldova",
    "ro": "Romania",
    "sk": "Slovakia",
    "ua": "Ukraine",
    "cz": "Czechia",
    "al": "Albania",
    "gr": "Greece",
    "es": "Spain",
    "it": "Italy",
    "cy": "Cyprus",
    "pt": "Portugal",
    "rs": "Serbia",
    "si": "Slovenia",
    "hr": "Croatia",
    "az": "Azerbaijan",
    "ge": "Georgia",
    "ae": "United Arab Emirates",
    "tr": "Turkey",
    "uz": "Uzbekistan",
    "kr": "South Korea",
    "jp": "Japan",
    "vn": "Vietnam",
    "id": "Indonesia",
    "my": "Malaysia",
    "sg": "Singapore",
    "th": "Thailand",
    "ph": "Philippines",
    "ar": "Argentina",
    "br": "Brazil",
    "ca": "Canada",
    "co": "Colombia",
    "mx": "Mexico",
    "pe": "Peru",
    "cl": "Chile",
    "eg": "Egypt",
    "ng": "Nigeria",
    "za": "South Africa",
    "au": "Australia",
    "nz": "New Zealand",
}

# Страны без своей героини: общая героиня, но свой флаг и название (все 63 страны Amnezia Premium теперь со своей героиней)
COUNTRY_NAMES = {
    "by": "Беларусь",
    "lt": "Литва",
    "lv": "Латвия",
    "kg": "Киргизия",
    "tj": "Таджикистан",
    "tm": "Туркменистан",
    "am": "Армения",
    "sa": "Саудовская Аравия",
    "tw": "Тайвань",
    "cn": "Китай",
    "is": "Исландия",
}

KEYWORDS = {
    "se": ["svecia", "sweden", "swe", "stockholm", "швец", "стокгольм"],
    "us": ["usa", "united states", "america", "new york", "nyc", "charlotte", "los angeles", "chicago", "dallas",
           "miami", "сша", "америк", "нью-йорк", "шарлотт", "лос-анджелес", "чикаго", "даллас", "майами"],
    "at": ["vena", "vienna", "wien", "austria", "вена", "австри"],
    "kz": ["kazahi", "kazakh", "almaty", "astana", "казах", "алматы", "астана"],
    "nl": ["amsterdam", "netherlands", "holland", "dutch", "амстердам", "нидерланд", "голланд"],
    "ru": ["piter", "spb", "petersburg", "moscow", "moskva", "russia",
           "питер", "спб", "петербург", "москва", "росси"],
    "de": ["germany", "deutschland", "frankfurt", "berlin", "munich", "falkenstein", "nuremberg",
           "герман", "франкфурт", "берлин", "мюнхен", "фалькенштайн", "нюрнберг"],
    "fi": ["finland", "suomi", "helsinki", "финлянд", "хельсинки"],
    "pl": ["poland", "polska", "warsaw", "warszawa", "krakow", "польш", "варшав", "краков"],
    "fr": ["france", "paris", "marseille", "франци", "париж", "марсел"],
    "gb": ["united kingdom", "england", "britain", "london", "manchester", "uk",
           "великобритан", "англи", "британ", "лондон", "манчестер"],
    "in": ["india", "mumbai", "bangalore", "delhi", "chennai", "индия", "индии", "мумба", "бангалор", "дели",
           "ченна"],
    "il": ["israel", "tel aviv", "jerusalem", "израил", "тель-авив", "иерусалим"],
    "hk": ["hong kong", "hongkong", "гонконг"],
    "gl": ["greenland", "nuuk", "гренланд", "нуук"],
    "dk": ["denmark", "danmark", "copenhagen", "копенгаген"],
    "no": ["norway", "norge", "oslo", "норвег", "осло"],
    "ee": ["estonia", "tallinn", "эстони", "таллин"],
    "be": ["belgium", "brussels", "бельги", "брюссел"],
    "ie": ["ireland", "dublin", "ирланд", "дублин"],
    "lu": ["luxembourg", "люксембург"],
    "ch": ["switzerland", "swiss", "zurich", "geneva", "швейцар", "цюрих", "женев"],
    "bg": ["bulgaria", "sofia", "болгари", "софия"],
    "hu": ["hungary", "budapest", "венгри", "будапешт"],
    "md": ["moldova", "chisinau", "молдов", "кишин"],
    "ro": ["romania", "bucharest", "румыни", "бухарест"],
    "sk": ["slovakia", "bratislava", "словаки", "братислав"],
    "ua": ["ukraine", "kyiv", "kiev", "украин", "киев"],
    "cz": ["czech", "prague", "praha", "чехи", "прага"],
    "al": ["albania", "tirana", "албани", "тиран"],
    "gr": ["greece", "athens", "греци", "афин"],
    "es": ["spain", "madrid", "barcelona", "испани", "мадрид", "барселон"],
    "it": ["italy", "milan", "rome", "итали", "милан", "рим"],
    "cy": ["cyprus", "limassol", "nicosia", "кипр", "лимасол"],
    "pt": ["portugal", "lisbon", "португал", "лиссабон"],
    "rs": ["serbia", "belgrade", "серби", "белград"],
    "si": ["slovenia", "ljubljana", "словени", "любляна"],
    "hr": ["croatia", "zagreb", "хорвати", "загреб"],
    "az": ["azerbaijan", "baku", "азербайджан", "баку"],
    "ge": ["georgia", "tbilisi", "грузия", "грузии", "тбилиси"],
    "ae": ["emirates", "dubai", "uae", "эмират", "дубай", "оаэ"],
    "tr": ["turkey", "turkiye", "istanbul", "турци", "стамбул"],
    "uz": ["uzbek", "tashkent", "узбек", "ташкент"],
    "kr": ["korea", "seoul", "корея", "корей", "сеул"],
    "jp": ["japan", "tokyo", "osaka", "япони", "токио", "осака"],
    "vn": ["vietnam", "hanoi", "вьетнам", "ханой"],
    "id": ["indonesia", "jakarta", "индонези", "джакарт"],
    "my": ["malaysia", "kuala lumpur", "малайзи", "куала"],
    "sg": ["singapore", "сингапур"],
    "th": ["thailand", "bangkok", "таиланд", "бангкок"],
    "ph": ["philippines", "manila", "филиппин", "манил"],
    "ar": ["argentina", "buenos aires", "аргентин", "буэнос"],
    "br": ["brazil", "brasil", "sao paulo", "бразили", "сан-паулу"],
    "ca": ["canada", "toronto", "montreal", "vancouver", "канад", "торонто", "монреал", "ванкувер"],
    "co": ["colombia", "bogota", "колумби", "богот"],
    "mx": ["mexico", "мексик"],
    "pe": ["peru", "lima", "перу", "лима"],
    "cl": ["chile", "santiago", "чили", "сантьяго"],
    "eg": ["egypt", "cairo", "египет", "египт", "каир"],
    "ng": ["nigeria", "lagos", "нигери", "лагос"],
    "za": ["south africa", "johannesburg", "cape town", "юар", "йоханнесбург", "кейптаун"],
    "au": ["australia", "sydney", "melbourne", "австрали", "сидней", "мельбурн"],
    "nz": ["new zealand", "zealand", "auckland", "новая зеландия", "окленд"],
}

GEO_CACHE_TTL = 30 * 24 * 3600
_geo_lock = threading.Lock()
_geo_pending: set = set()


def country_name(cc: str) -> str:
    cc = (cc or "").lower()
    if cc in THEMES and cc != "default":
        return THEMES[cc][0]
    return COUNTRY_NAMES.get(cc, cc.upper())


def known_countries() -> list:
    """Для выпадающего списка «Страна»: [(код, название)], сначала страны со своими героинями."""
    own = sorted(((c, v[0]) for c, v in THEMES.items() if c != "default"), key=lambda x: x[1])
    rest = sorted(COUNTRY_NAMES.items(), key=lambda x: x[1])
    return own + rest


def normalize_country(value) -> str:
    v = str(value or "").strip().lower()
    if v in ("", "auto", "авто"):
        return ""
    if not re.match(r"^[a-z]{2}$", v):
        raise ValueError("Страна: двухбуквенный код (например, de) или пусто = автоматически")
    return v


def normalize_theme_override(value) -> str:
    """Ручная героиня: код из THEMES (не default) или пусто = авто по серверу / VPN."""
    if value is None:
        return ""
    if not isinstance(value, str):
        raise ValueError("theme_override: ожидается строка")
    v = value.strip().lower()
    if v in ("", "auto", "авто", "default"):
        return ""
    if v not in THEMES:
        raise ValueError("theme_override: код страны со своей героиней или пусто")
    return v


def heroine_gallery() -> list:
    """63 страны со своей героиней: русское и английское имя, флаг, портрет, фон."""
    rows = []
    for code, (name, accent, accent2, glow) in THEMES.items():
        if code == "default":
            continue
        rows.append({
            "code": code,
            "name": name,
            "name_en": EN_NAMES.get(code, ""),
            "flag": _flag_url(code),
            "heroine": f"/theme/heroines/heroine_{code}.webp",
            "background": f"/theme/backgrounds/bg_{code}.webp",
            "accent": accent,
            "accent2": accent2,
            "glow": glow,
        })
    rows.sort(key=lambda r: r["name"])
    return rows


def by_name(name: str) -> Optional[str]:
    n = (name or "").lower()
    for cc, words in KEYWORDS.items():
        for w in words:
            # короткие слова («usa», «uk», «спб», «вена», «дели») — только целиком,
            # чтобы «Ukraine», «недели», «Swedbank» не срабатывали
            if len(w) <= 4:
                if re.search(rf"(?<!\w){re.escape(w)}(?!\w)", n):
                    return cc
            elif w in n:
                return cc
    return None


def _read_cache(path) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            data = json.load(f)
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def _geo_fetch(ip: str, cache_path: str, fetch=None) -> None:
    try:
        if fetch:
            cc = fetch(ip)
        else:
            url = f"http://ip-api.com/json/{ip}?fields=status,countryCode"
            with urllib.request.urlopen(url, timeout=5) as r:
                data = json.load(r)
            cc = data.get("countryCode", "").lower() if data.get("status") == "success" else ""
        cc = cc if re.match(r"^[a-z]{2}$", cc or "") else ""
        with _geo_lock:
            cache = _read_cache(cache_path)
            cache[ip] = {"cc": cc, "t": time.time()}
            tmp = cache_path + ".tmp"
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(cache, f)
            os.replace(tmp, cache_path)
    except Exception as e:   # сеть недоступна и т. п. — просто без страны
        log.info("GeoIP: не удалось определить страну (%s)", type(e).__name__)
    finally:
        with _geo_lock:
            _geo_pending.discard(ip)


def by_geoip(host: str, cache_path: Optional[str], background: bool = True, fetch=None) -> Optional[str]:
    """Страна по IP из кэша; если в кэше нет — запускает фоновый запрос и пока возвращает None."""
    try:
        ip = ipaddress.ip_address(str(host or "").strip("[]"))
    except ValueError:
        return None                       # домен — не резолвим (лишний DNS-запрос)
    if not ip.is_global or not cache_path:
        return None
    key = str(ip)
    with _geo_lock:
        hit = _read_cache(cache_path).get(key)
    if hit and time.time() - float(hit.get("t", 0)) < GEO_CACHE_TTL:
        return hit.get("cc") or None
    with _geo_lock:
        if key in _geo_pending:
            return (hit or {}).get("cc") or None
        _geo_pending.add(key)
    if background:
        threading.Thread(target=_geo_fetch, args=(key, cache_path, fetch), daemon=True).start()
        return (hit or {}).get("cc") or None
    _geo_fetch(key, cache_path, fetch)
    with _geo_lock:
        return (_read_cache(cache_path).get(key) or {}).get("cc") or None


def detect_country(name: str, host: str = "", manual: str = "", geoip: bool = False,
                   cache_path: Optional[str] = None) -> tuple:
    """-> (код страны или "", источник: manual | name | geoip | none)."""
    m = (manual or "").strip().lower()
    if re.match(r"^[a-z]{2}$", m):
        return m, "manual"
    cc = by_name(name)
    if cc:
        return cc, "name"
    if geoip:
        cc = by_geoip(host, cache_path)
        if cc:
            return cc, "geoip"
    return "", "none"


def _flag_url(cc: str) -> Optional[str]:
    if cc and (ASSETS_DIR / "flags" / f"{cc}.svg").is_file():
        return f"/theme/flags/{cc}.svg"
    return None


def theme_for(name: str, host: str = "", manual: str = "", geoip: bool = False,
              cache_path: Optional[str] = None) -> dict:
    cc, source = detect_country(name, host, manual, geoip, cache_path)
    key = cc if cc in THEMES else "default"
    _, accent, accent2, glow = THEMES[key]
    return {"country": cc, "country_name": country_name(cc) if cc else "", "source": source, "key": key,
            "flag": _flag_url(cc), "heroine": f"/theme/heroines/heroine_{key}.webp",
            "background": f"/theme/backgrounds/bg_{key}.webp",
            "accent": accent, "accent2": accent2, "glow": glow}


def asset(path: str):
    """URL /theme/... -> (bytes, content-type) или None. Только файлы из theme_assets по белому списку имён."""
    m = ASSET_RE.match(path or "")
    if not m:
        return None
    sub, name, ext = m.groups()
    if (sub == "flags") != (ext == "svg"):
        return None
    p = ASSETS_DIR / sub / f"{name}.{ext}"
    try:
        return p.read_bytes(), CONTENT_TYPES[ext]
    except OSError:
        return None
