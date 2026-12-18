# -*- coding: utf-8 -*-
"""Веб-панель: http.server из стандартной библиотеки, одна HTML-страница без внешних зависимостей.
Данные — только чтение SQLite-истории. По умолчанию слушает 127.0.0.1 (доступ только с этого компьютера).

Страница «Настройки» (режим приложения) включается, если передан SettingsContext:
  * запросы принимаются только с loopback-адреса;
  * заголовок Host должен быть 127.0.0.1/localhost (защита от DNS-rebinding);
  * Origin (если есть) — только эта же страница;
  * каждый запрос несёт X-Amnezia-Token — случайный токен сессии, встроенный в страницу (CSRF);
  * пароли и токен Telegram в ответах не возвращаются никогда.
"""
from __future__ import annotations

import hmac
import ipaddress
import json
import logging
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlparse

import dashboard_api as api
import theme

log = logging.getLogger("amnezia_monitor.dashboard")
# В собранном .exe (PyInstaller) файлы данных лежат в sys._MEIPASS
_BASE = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
HTML_PATH = _BASE / "dashboard.html"
_BRAND = {
    "/brand/icon.png": (_BASE / "assets" / "brand" / "icon-128.png", "image/png"),
    "/favicon.ico": (_BASE / "assets" / "brand" / "favicon.ico", "image/x-icon"),
}
MAX_BODY = 64 * 1024
LOCAL_HOSTNAMES = ("127.0.0.1", "localhost", "[::1]")


def local_vpn_status(refresh: bool = False) -> dict:
    """Состояние локального VPN. Не блокирует ответ: GeoIP идёт в фоне."""
    empty = {"active": False, "iface": "", "country": None, "error": None, "pending": False}
    try:
        import local_vpn
        watch = local_vpn.shared()
        if refresh:
            watch.poke(force=True)
        snap = watch.snapshot()
        return snap if isinstance(snap, dict) else empty
    except Exception:
        log.info("local vpn status failed")
        return empty


def render_html(snapshot: dict = None, demo: bool = False, settings_token: str = None,
                first_run: bool = False, animations: bool = True, theme_override: str = "") -> str:
    html = HTML_PATH.read_text(encoding="utf-8")
    try:
        override = theme.normalize_theme_override(theme_override)
    except ValueError:
        override = ""
    meta = {"demo": demo, "animations": bool(animations), "theme_override": override}
    if settings_token:
        meta.update({"settings": True, "token": settings_token, "first_run": first_run})
    gallery = json.dumps(theme.heroine_gallery(), ensure_ascii=False).replace("</", "<\\/")
    inject = (f"<script>window.__META__ = {json.dumps(meta, ensure_ascii=False)};"
              f"window.__GALLERY__ = {gallery};</script>")
    if snapshot is not None:   # статическая версия: данные встраиваются в страницу
        data = json.dumps(snapshot, ensure_ascii=False).replace("</", "<\\/")
        inject += f"<script>window.__DATA__ = {data};</script>"
    return html.replace("<!--STATIC_DATA-->", inject)


def _is_loopback(addr: str) -> bool:
    try:
        return ipaddress.ip_address(addr.split("%")[0]).is_loopback
    except ValueError:
        return False


UPDATE_POSTS = ("/api/update/check", "/api/update/download", "/api/update/restart", "/api/update/skip",
                "/api/update/settings", "/api/update/open", "/api/update/ack")


def make_handler(store_factory, cfg, demo=False, settings=None):
    """cfg — Config или функция, возвращающая актуальный Config (перечитывается после сохранения)."""
    get_cfg = cfg if callable(cfg) else (lambda: cfg)

    class Handler(BaseHTTPRequestHandler):
        server_version = "AmneziaMonitor"

        def log_message(self, fmt, *args):
            log.info("%s %s", self.address_string(), fmt % args)

        def _send(self, code, body: bytes, ctype: str, cache: str = "no-store"):
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", cache)
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("X-Frame-Options", "DENY")
            self.send_header("Referrer-Policy", "no-referrer")
            if ctype.startswith("image/svg"):     # SVG-флаги: без скриптов, даже если открыть напрямую
                self.send_header("Content-Security-Policy", "default-src 'none'; style-src 'unsafe-inline'")
            if ctype.startswith("text/html"):
                self.send_header("Content-Security-Policy",
                                 "default-src 'none'; script-src 'unsafe-inline'; style-src 'unsafe-inline'; "
                                 "img-src 'self' data:; connect-src 'self'; frame-ancestors 'none'; base-uri 'none'; "
                                 "form-action 'none'")
            self.end_headers()
            self.wfile.write(body)

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False).encode("utf-8"), "application/json; charset=utf-8")

        # ---- защита API настроек -------------------------------------------------------------
        def _local_request_ok(self) -> bool:
            if not _is_loopback(self.client_address[0]):
                return False
            host = (self.headers.get("Host") or "").strip().lower()
            hostname = host.rsplit(":", 1)[0] if not host.endswith("]") else host
            if hostname not in LOCAL_HOSTNAMES:
                return False
            origin = self.headers.get("Origin")
            if origin and origin.lower() not in (f"http://{host}",):
                return False
            return True

        def _settings_guard(self) -> bool:
            if settings is None:
                self._json({"error": "settings disabled"}, 404)
                return False
            if not self._local_request_ok():
                self._json({"error": "forbidden"}, 403)
                return False
            tok = self.headers.get("X-Amnezia-Token") or ""
            if not hmac.compare_digest(tok.encode(), settings.token.encode()):
                self._json({"error": "bad token"}, 403)
                return False
            return True

        def _read_json(self):
            if (self.headers.get("Content-Type") or "").split(";")[0].strip() != "application/json":
                raise ValueError("нужен Content-Type: application/json")
            n = int(self.headers.get("Content-Length") or 0)
            if n <= 0 or n > MAX_BODY:
                raise ValueError("пустой или слишком большой запрос")
            obj = json.loads(self.rfile.read(n).decode("utf-8"))
            if not isinstance(obj, dict):
                raise ValueError("ожидался JSON-объект")
            return obj

        # ---- маршруты ----------------------------------------------------------------------
        def do_GET(self):
            u = urlparse(self.path)
            q = parse_qs(u.query)
            try:
                brand = _BRAND.get(u.path)
                if brand is not None:
                    try:
                        data = brand[0].read_bytes()
                    except OSError:
                        return self._json({"error": "not found"}, 404)
                    return self._send(200, data, brand[1], cache="max-age=86400")
                if u.path.startswith("/theme/"):     # флаги и героини из theme_assets (белый список имён)
                    found = theme.asset(u.path)
                    if not found:
                        return self._json({"error": "not found"}, 404)
                    return self._send(200, found[0], found[1], cache="max-age=86400")
                if u.path in ("/", "/index.html"):
                    cfg_page = get_cfg()
                    first = bool(settings) and not cfg_page.servers
                    page = render_html(demo=demo, settings_token=settings.token if settings and
                                       self._local_request_ok() else None, first_run=first,
                                       animations=getattr(cfg_page, "animations", True),
                                       theme_override=getattr(cfg_page, "theme_override", ""))
                    return self._send(200, page.encode("utf-8"), "text/html; charset=utf-8")
                if u.path == "/api/settings":
                    if self._settings_guard():
                        self._json(settings.get())
                    return
                if u.path == "/api/update/status":
                    if self._settings_guard():
                        if getattr(settings, "updates", None) is None:
                            return self._json({"error": "updates disabled"}, 404)
                        self._json(settings.updates.status())
                    return
                if u.path == "/api/health":
                    return self._json({"ok": True, "time": time.time(), "app": "amnezia-monitor"})
                if u.path == "/api/local-vpn":
                    refresh = (q.get("refresh") or [""])[0] in ("1", "true", "yes")
                    return self._json(local_vpn_status(refresh))
                cfg_now = get_cfg()
                store = store_factory()
                try:
                    if u.path == "/api/servers":
                        return self._json(api.api_servers(store, cfg_now))
                    if u.path == "/api/overview":
                        return self._json(api.api_overview(store, cfg_now))
                    if u.path == "/api/cascade":
                        return self._json(api.api_cascade(store, cfg_now))
                    if u.path == "/api/blocks":
                        name = (q.get("name") or [""])[0]
                        if name not in api.server_names(store, cfg_now):
                            return self._json({"error": "unknown server"}, 404)
                        return self._json(api.api_blocks(store, name))
                    if u.path == "/api/server":
                        name = (q.get("name") or [""])[0]
                        if name not in api.server_names(store, cfg_now):
                            return self._json({"error": "unknown server"}, 404)
                        hours = min(168.0, max(1.0, float((q.get("hours") or ["24"])[0])))
                        return self._json(api.api_server(store, cfg_now, name, hours=hours))
                finally:
                    store.db.close()
                self._json({"error": "not found"}, 404)
            except Exception as e:  # pragma: no cover
                log.exception("API error")
                self._json({"error": type(e).__name__}, 500)

        def do_POST(self):
            u = urlparse(self.path)
            if u.path not in ("/api/settings", "/api/settings/test", "/api/app/quit", "/api/server/dns-log",
                              "/api/settings/trust-hostkey", "/api/blocks/check", "/api/blocks/local",
                              "/api/appearance", "/api/settings/cascade-import",
                              "/api/ru-watch", "/api/ru-list", "/api/ru-install",
                              "/api/settings/export", "/api/settings/import",
                              "/api/tune/diagnose", "/api/tune/apply") and u.path not in UPDATE_POSTS:
                return self._json({"error": "not found"}, 404)
            if not self._settings_guard():
                return
            try:
                payload = self._read_json()
            except Exception as e:
                return self._json({"error": str(e)}, 400)
            try:
                if u.path == "/api/settings":
                    return self._json(settings.save(payload))
                if u.path == "/api/settings/export":
                    return self._json(settings.export_backup(payload))
                if u.path == "/api/settings/import":
                    return self._json(settings.import_backup(payload))
                if u.path == "/api/appearance":
                    return self._json(settings.appearance(payload))
                if u.path == "/api/ru-watch":
                    return self._json(settings.ru_watch(payload))
                if u.path == "/api/ru-list":
                    return self._json(settings.ru_list(payload))
                if u.path == "/api/ru-install":
                    return self._json(settings.ru_install(payload))
                if u.path == "/api/tune/diagnose":
                    return self._json(settings.tune_diagnose(payload))
                if u.path == "/api/tune/apply":
                    return self._json(settings.tune_apply(payload))
                if u.path == "/api/settings/cascade-import":
                    return self._json(settings.cascade_import(payload))
                if u.path == "/api/settings/test":
                    return self._json(settings.test(payload))
                if u.path == "/api/settings/trust-hostkey":
                    return self._json(settings.trust_hostkey(payload))
                if u.path == "/api/server/dns-log":
                    return self._json(settings.dns_log(payload))
                if u.path == "/api/blocks/check":
                    return self._json(settings.block_check(payload))
                if u.path == "/api/blocks/local":
                    return self._json(settings.block_local(payload))
                if u.path in UPDATE_POSTS:
                    return self._json(settings.update_action(u.path.rsplit("/", 1)[1], payload))
                if u.path == "/api/app/quit":
                    if not settings.on_quit:
                        return self._json({"error": "not available"}, 404)
                    self._json({"ok": True})
                    threading.Timer(0.3, settings.on_quit).start()
                    return
            except ValueError as e:          # SettingsError — понятный текст для пользователя
                return self._json({"error": str(e)}, 400)
            except Exception as e:
                log.error("Ошибка настроек: %s", type(e).__name__)
                return self._json({"error": "внутренняя ошибка: " + type(e).__name__}, 500)

        def do_HEAD(self):
            self.send_response(200)
            self.end_headers()
    return Handler


def make_server(store_factory, cfg, host="127.0.0.1", port=8765, demo=False, settings=None):
    if settings is not None and host not in ("127.0.0.1", "localhost", "::1"):
        raise ValueError("Страница настроек доступна только при запуске на 127.0.0.1")
    return ThreadingHTTPServer((host, port), make_handler(store_factory, cfg, demo, settings))


def serve(store_factory, cfg, host="127.0.0.1", port=8765, background_task=None, demo=False):
    if host not in ("127.0.0.1", "localhost", "::1"):
        print("ВНИМАНИЕ: панель доступна из сети и не защищена паролем. Открывайте её только в доверенной сети.")
    httpd = make_server(store_factory, cfg, host, port, demo)
    if background_task:
        threading.Thread(target=background_task, daemon=True).start()
    print(f"Панель: http://{'127.0.0.1' if host in ('0.0.0.0', '::') else host}:{port}/  (Ctrl+C — выход)")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        httpd.server_close()
