# -*- coding: utf-8 -*-
"""Amnezia Monitor — режим «приложения» для Windows (и для Linux тоже работает).

Двойной щелчок по AmneziaMonitor.exe:
  * данные и настройки — в %APPDATA%\\AmneziaMonitor\\ (servers.yaml, amnezia_monitor.db, журнал);
  * в фоне опрашиваются серверы (только чтение), веб-панель — на http://127.0.0.1:<порт>/;
  * открывается браузер; при первом запуске (серверов нет) — сразу страница «Настройки»;
  * значок в трее (Открыть панель / Папка с данными / Выход) или консольное окно «закройте, чтобы остановить»;
  * повторный запуск не создаёт второй экземпляр, а просто открывает браузер.
"""
from __future__ import annotations

import argparse
import json
import logging
import logging.handlers
import os
import secrets
import socket
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request
import webbrowser
from pathlib import Path

if not getattr(sys, "frozen", False):
    sys.path.insert(0, str(Path(__file__).resolve().parent))

import amnezia_monitor as am   # noqa: E402
import app_settings            # noqa: E402
import blockcheck              # noqa: E402
import app_window              # noqa: E402
import hostkeys                 # noqa: E402
import dashboard               # noqa: E402
import updater                 # noqa: E402

log = logging.getLogger("amnezia_monitor.app")
APP_NAME = "AmneziaMonitor"
DEFAULT_PORT = 8765


# --------------------------------------------------------------------------- пути и журнал
def default_data_dir() -> Path:
    if os.environ.get("AMNEZIA_APP_DIR"):
        return Path(os.environ["AMNEZIA_APP_DIR"])
    if sys.platform.startswith("win"):
        return Path(os.environ.get("APPDATA") or Path.home() / "AppData" / "Roaming") / APP_NAME
    return Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config") / "amnezia-monitor"


def setup_logging(data_dir: Path, verbose: bool, console: bool):
    root = logging.getLogger()
    root.setLevel(logging.INFO if verbose else logging.WARNING)
    fh = logging.handlers.RotatingFileHandler(data_dir / "amnezia-monitor.log", maxBytes=1_000_000,
                                              backupCount=3, encoding="utf-8")
    fh.setFormatter(logging.Formatter("%(asctime)s %(levelname)s %(name)s: %(message)s"))
    root.addHandler(fh)
    if console and sys.stderr is not None:       # в .exe без консоли sys.stderr = None
        root.addHandler(logging.StreamHandler())
    logging.getLogger("paramiko").setLevel(logging.WARNING)


def say(text: str):
    if sys.stdout is not None:
        try:
            print(text, flush=True)
        except Exception:
            pass


# --------------------------------------------------------------------------- один экземпляр
class InstanceLock:
    """Файловая блокировка в папке данных: второй запуск видит, что программа уже работает."""

    def __init__(self, data_dir: Path):
        self.path = data_dir / "app.lock"
        self.port_file = data_dir / "app.port"
        self.fh = None

    def acquire(self) -> bool:
        self.fh = open(self.path, "a+")
        try:
            if sys.platform.startswith("win"):
                import msvcrt
                self.fh.seek(0)
                msvcrt.locking(self.fh.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.fh.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.fh.close()
            self.fh = None
            return False

    def write_port(self, port: int):
        self.port_file.write_text(str(port), encoding="ascii")

    @property
    def show_path(self) -> Path:
        return self.path.parent / "app.show"

    def request_show(self) -> None:
        """Второй запуск просит уже работающую копию показать своё окно."""
        self.show_path.write_text("1", encoding="ascii")

    def consume_show_request(self) -> bool:
        path = self.show_path
        try:
            if not path.exists():
                return False
            path.unlink()
            return True
        except OSError:
            return False

    def running_url(self):
        try:
            port = int(self.port_file.read_text(encoding="ascii").strip())
        except (OSError, ValueError):
            return None
        url = f"http://127.0.0.1:{port}/"
        try:
            with urllib.request.urlopen(url + "api/health", timeout=3) as r:
                if json.loads(r.read()).get("app") == "amnezia-monitor":
                    return url
        except Exception:
            return None
        return None

    def release(self):
        if self.fh:
            try:
                self.fh.close()
            except Exception:
                pass
            self.fh = None


# --------------------------------------------------------------------------- конфигурация
class ConfigHolder:
    """Держит актуальный Config; перечитывает servers.yaml после сохранения настроек."""

    def __init__(self, path: Path, db_path: Path):
        self.path, self.db_path = path, db_path
        self.lock = threading.Lock()
        self.cfg = am.Config(servers=[], db_path=str(db_path))
        self.error = None
        self.mtime = None
        self.reload(force=True)

    def reload(self, force=False):
        try:
            mtime = self.path.stat().st_mtime
        except OSError:
            mtime = None
        if not force and mtime == self.mtime:
            return
        try:
            cfg = am.load_config(str(self.path), allow_empty=True)
            cfg.db_path = str(self.db_path)          # база всегда в папке данных
            with self.lock:
                self.cfg, self.error, self.mtime = cfg, None, mtime
        except am.ConfigError as e:
            self.error, self.mtime = str(e), mtime
            log.error("Ошибка конфигурации: %s", e)

    def get(self) -> am.Config:
        with self.lock:
            return self.cfg


def ensure_config(path: Path):
    if not path.exists():
        app_settings.write_raw(path, {"interval": 60, "servers": []})


# --------------------------------------------------------------------------- цикл опроса
def monitor_loop(holder: ConfigHolder, stop: threading.Event, wake: threading.Event):
    store = am.Store(str(holder.db_path))
    while not stop.is_set():
        holder.reload()
        cfg = holder.get()
        t0 = time.time()
        if cfg.servers:
            try:
                am.do_check(cfg, store, am.Notifier(cfg))
                am.maybe_daily(cfg, store, am.Notifier(cfg))
            except Exception as e:
                log.exception("Ошибка цикла опроса: %s", e)
        wake.wait(max(1.0, cfg.interval - (time.time() - t0)))
        wake.clear()
    store.db.close()


def update_check_loop(updates, stop: threading.Event, first_delay: float = 6.0, every: float = updater.CHECK_INTERVAL):
    """Проверка новой версии при запуске и раз в несколько часов. Только читает api.github.com, ничего не ставит."""
    if stop.wait(first_delay):
        return
    while True:
        try:
            if updates.auto_check_due():
                updates.check(manual=False)
        except Exception:
            log.exception("Проверка обновлений")
        if stop.wait(every):
            return


# --------------------------------------------------------------------------- трей
def brand_dir() -> Path:
    """Картинки значка. В .exe они лежат рядом с dashboard.html (sys._MEIPASS)."""
    base = Path(getattr(sys, "_MEIPASS", Path(__file__).resolve().parent))
    return base / "assets" / "brand"


def make_icon_image(size: int = 64):
    """Значок трея: тот же неоновый портрет, что у окна и .exe. Углы за скруглением прозрачные."""
    from PIL import Image, ImageDraw
    path = brand_dir() / "icon-1024.png"
    try:
        with Image.open(path) as src:
            img = src.convert("RGBA")
            img.load()
            img = img.copy()
    except OSError:
        log.warning("Нет файла значка %s — рисую запасной", path)
        img = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        ImageDraw.Draw(img).rounded_rectangle([0, 0, size - 1, size - 1], max(4, size // 5), fill=(1, 5, 9, 255))
        return img
    if img.size != (size, size):
        img = img.resize((size, size), Image.Resampling.LANCZOS)
    return img


def open_folder(path: Path):
    try:
        if sys.platform.startswith("win"):
            os.startfile(str(path))  # noqa: S606
        elif sys.platform == "darwin":
            subprocess.Popen(["open", str(path)])
        else:
            subprocess.Popen(["xdg-open", str(path)])
    except Exception as e:
        log.error("Не удалось открыть папку: %s", e)


def run_tray(url: str, data_dir: Path, quit_cb, stop: threading.Event, on_open=None, block: bool = True):
    """Значок в трее. block=False запускает его в фоне и возвращает icon (или None)."""
    try:
        import pystray
    except Exception as e:
        log.warning("Значок в трее недоступен (%s) — работаю в консольном режиме", type(e).__name__)
        return None if not block else False

    def open_panel():
        if on_open is not None:
            on_open()
        else:
            webbrowser.open(url)

    icon = pystray.Icon(APP_NAME, make_icon_image(), "Amnezia Monitor — мониторинг VPN", menu=pystray.Menu(
        pystray.MenuItem("Открыть панель", lambda: open_panel(), default=True),
        pystray.MenuItem("Папка с данными", lambda: open_folder(data_dir)),
        pystray.Menu.SEPARATOR,
        pystray.MenuItem("Выход", lambda: quit_cb()),
    ))

    def _run():
        try:
            icon.run()
        except Exception as e:
            log.warning("Трей не запустился (%s)", type(e).__name__)

    if not block:
        threading.Thread(target=_run, name="tray", daemon=True).start()
        return icon
    threading.Thread(target=lambda: (stop.wait(), icon.stop()), daemon=True).start()
    try:
        _run()
    except Exception:
        return False
    return True


# --------------------------------------------------------------------------- запуск
def bind_server(make, preferred: int):
    for port in (preferred, 0):
        try:
            return make(port)
        except OSError:
            if port == 0:
                raise
            log.warning("Порт %s занят — выбираю свободный", preferred)


def add_args(p: argparse.ArgumentParser):
    p.add_argument("--port", type=int, default=DEFAULT_PORT, help="порт панели (если занят — любой свободный)")
    p.add_argument("--data-dir", help="папка данных (по умолчанию %%APPDATA%%\\AmneziaMonitor)")
    p.add_argument("--no-browser", action="store_true",
                   help="не открывать окно и не открывать браузер (фоновый режим)")
    p.add_argument("--no-tray", action="store_true", help="без значка в трее (консольный режим)")
    p.add_argument("--exit-after", type=float, help=argparse.SUPPRESS)   # для тестов/проверки
    p.add_argument("--verbose", "-v", action="store_true")


def activate_existing(lock: InstanceLock, *, no_browser: bool, window_mode: bool, open_external) -> int:
    """Вторая копия не создаёт процесс. В режиме окна просит первую показать его, без браузера."""
    url = lock.running_url()
    if not url:
        say("Похоже, программа уже запущена, но не отвечает. Попробуйте ещё раз через минуту.")
        return 1
    say(f"Amnezia Monitor уже запущен: {url}")
    if window_mode:
        lock.request_show()
        return 0
    if not no_browser:
        open_external(url)
    return 0


def _wait_until_stopped(stop: threading.Event) -> None:
    say("=" * 64)
    say(" Amnezia Monitor работает")
    say(" Чтобы остановить — закройте это окно или нажмите Ctrl+C.")
    say("=" * 64)
    try:
        while not stop.wait(0.5):
            pass
    except KeyboardInterrupt:
        pass


def run(args) -> int:
    demo = bool(getattr(args, "demo", False))
    if demo:
        data_dir = Path(args.data_dir) if args.data_dir else Path(tempfile.mkdtemp(prefix="amnezia-app-demo-"))
    else:
        data_dir = Path(args.data_dir) if args.data_dir else default_data_dir()
    data_dir.mkdir(parents=True, exist_ok=True)
    setup_logging(data_dir, args.verbose, console=args.no_tray)

    lock = InstanceLock(data_dir)
    window_mode = app_window.wants_desktop_window(bool(args.no_browser))
    if not lock.acquire():
        return activate_existing(lock, no_browser=bool(args.no_browser), window_mode=window_mode,
                                 open_external=webbrowser.open)

    config_path = data_dir / "servers.yaml"
    db_path = data_dir / "amnezia_monitor.db"
    # Свой known_hosts программы; ~/.ssh/known_hosts только читается.
    hostkeys.set_store_path(data_dir / "known_hosts")
    if demo:
        import demo_data
        demo_data.demo_store(str(db_path))
        if not config_path.exists():
            app_settings.write_raw(config_path, {"interval": 60, "servers": [
                dict({"name": s.name, "host": s.host, "port": s.port, "user": s.user,
                      "notes": "демо-сервер", "country": s.country}, **app_settings._secret_fields(s.password, "password", "password_enc"))
                for s in demo_data.DEMO_SERVERS]})
    else:
        ensure_config(config_path)
        am.Store(str(db_path)).db.close()
    holder = ConfigHolder(config_path, db_path)

    stop, wake = threading.Event(), threading.Event()
    httpd_box = {}
    ui = app_window.DesktopWindow(data_dir) if window_mode else None
    tray_box = {}
    quit_state = {"done": False}

    def quit_app():
        log.info("Остановка по запросу пользователя")
        stop.set()
        wake.set()
        if ui is not None:
            ui.quitting = True
            ui.destroy()
        icon = tray_box.get("icon")
        if icon is not None:
            try:
                icon.stop()
            except Exception:
                log.exception("Не удалось убрать значок из трея")
        if quit_state["done"]:
            return
        quit_state["done"] = True
        if httpd_box.get("httpd"):
            threading.Thread(target=httpd_box["httpd"].shutdown, daemon=True).start()

    def on_saved():
        holder.reload(force=True)
        wake.set()                                   # опрос сразу с новыми настройками

    if demo:                                         # демо: без сетевых проверок
        import demo_data
        blocks = blockcheck.BlockChecker(lambda: am.Store(str(db_path)), holder.get,
                                         checkhost_factory=demo_data.DemoCheckHost, local=demo_data.demo_local_probe)
    else:
        blocks = blockcheck.BlockChecker(lambda: am.Store(str(db_path)), holder.get)
    updates = None if demo else updater.UpdateManager(data_dir, on_exit=quit_app)
    ctx = app_settings.SettingsContext(config_path, secrets.token_urlsafe(32), str(data_dir),
                                       on_saved=on_saved, on_quit=quit_app, blocks=blocks,
                                       on_appearance=lambda: holder.reload(force=True), updates=updates)
    httpd = bind_server(lambda port: dashboard.make_server(lambda: am.Store(str(db_path)), holder.get,
                                                           "127.0.0.1", port, demo, ctx), args.port)
    httpd_box["httpd"] = httpd
    port = httpd.server_address[1]
    lock.write_port(port)
    url = f"http://127.0.0.1:{port}/"
    threading.Thread(target=httpd.serve_forever, name="http", daemon=True).start()
    if not demo:
        threading.Thread(target=monitor_loop, args=(holder, stop, wake), name="monitor", daemon=True).start()
        threading.Thread(target=blocks.periodic_loop, args=(stop,), name="blockcheck", daemon=True).start()
        threading.Thread(target=update_check_loop, args=(updates, stop), name="update-check", daemon=True).start()
        updater.clean_old_helpers()
    log.warning("Amnezia Monitor запущен: %s (данные: %s)", url, data_dir)
    open_url = url + ("#settings" if not holder.get().servers else "")
    if args.exit_after:
        threading.Timer(args.exit_after, quit_app).start()

    if window_mode:
        def start_tray():
            if args.no_tray or tray_box.get("icon") is not None:
                return
            tray_box["icon"] = run_tray(url, data_dir, quit_app, stop, on_open=ui.show, block=False)
            ui.tray_running = tray_box.get("icon") is not None

        ui.watch_show_requests(lock, stop)
        opened = ui.run(open_url, on_ready=start_tray)
        if not opened and not stop.is_set():
            if ui.browser_wanted:          # запасной вариант — только с согласия пользователя
                webbrowser.open(open_url)
            start_tray()
            if ui.tray_running:
                _wait_until_stopped(stop)
            else:
                quit_app()
                httpd.server_close()
                lock.release()
                return 3
    else:
        if not args.no_browser:
            threading.Timer(0.5, lambda: webbrowser.open(open_url)).start()
        tray_ok = False
        if not args.no_tray:
            tray_ok = bool(run_tray(url, data_dir, quit_app, stop))
        if not tray_ok:
            say("=" * 64)
            say(" Amnezia Monitor работает" + (" (ДЕМО-данные)" if demo else ""))
            say(f" Панель:  {url}")
            say(f" Данные:  {data_dir}")
            say(" Чтобы остановить — закройте это окно или нажмите Ctrl+C.")
            say("=" * 64)
            try:
                while not stop.wait(0.5):
                    pass
            except KeyboardInterrupt:
                pass
    quit_app()
    httpd.server_close()
    lock.release()
    return 0 if not (ui and ui.failure) else 3


def main(argv=None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv and argv[0] == "--update-selftest":       # служебный режим: проверка нового exe перед подменой
        return updater.selftest_main(argv[1] if len(argv) > 1 else "")
    if "--apply-update" in argv:                       # служебный режим: помощник подмены файлов
        return updater.helper_main(argv)
    p = argparse.ArgumentParser(prog="AmneziaMonitor", description="Amnezia Monitor: мониторинг + веб-панель")
    p.add_argument("--demo", action="store_true", help="демо-данные, без подключения к серверам")
    add_args(p)
    return run(p.parse_args(argv))


if __name__ == "__main__":
    sys.exit(main())
