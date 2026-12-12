# -*- coding: utf-8 -*-
"""Настройки для страницы «Настройки»: чтение/запись servers.yaml, проверка подключения.

Пароли и токен никогда не возвращаются в браузер: наружу уходит только признак «сохранён».
Пустое поле пароля при редактировании = оставить прежний пароль.
"""
from __future__ import annotations

import os
import re
import socket
import tempfile
import time
from pathlib import Path

import yaml

import secrets_store
import theme
from version import __version__

NAME_RE = re.compile(r"^[\w.\- ]{1,40}$", re.UNICODE)
HOST_RE = re.compile(r"^[A-Za-z0-9.\-:\[\]]{1,253}$")
USER_RE = re.compile(r"^[A-Za-z0-9._\-]{1,32}$")
MIN_INTERVAL, MAX_INTERVAL = 15, 3600

HEADER = ("# Файл создан программой Amnezia Monitor (страница «Настройки»).\n"
          "# Пароли и токен: {how}.\n"
          "# Не пересылайте этот файл и не выкладывайте его в общий доступ.\n")


class SettingsError(ValueError):
    pass


def read_raw(path) -> dict:
    p = Path(path)
    if not p.is_file():
        return {"servers": []}
    return yaml.safe_load(p.read_text(encoding="utf-8")) or {"servers": []}


def write_raw(path, raw: dict) -> None:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    how = ("зашифрованы DPAPI (расшифровать может только этот пользователь Windows на этом ПК)"
           if secrets_store.IS_WINDOWS else "хранятся открытым текстом, файл доступен только владельцу (chmod 600)")
    text = HEADER.format(how=how) + yaml.safe_dump(raw, allow_unicode=True, sort_keys=False)
    fd, tmp = tempfile.mkstemp(dir=str(p.parent), prefix=".servers-", suffix=".tmp")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        secrets_store.restrict_file(tmp)
        os.replace(tmp, p)                      # атомарная замена
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)
    secrets_store.restrict_file(p)


def _has_password(s: dict) -> bool:
    return bool(s.get("password") or s.get("password_enc") or s.get("password_env"))


def public_view(raw: dict) -> dict:
    """То, что можно отдать в браузер: без паролей и токенов."""
    tg = raw.get("telegram") or {}
    servers = []
    for s in raw.get("servers") or []:
        servers.append({
            "name": s.get("name", ""), "host": s.get("host", ""), "port": int(s.get("port", 22)),
            "user": s.get("user", "root"), "key_path": s.get("key_path") or "", "notes": s.get("notes") or "",
            "has_password": _has_password(s), "password_env": s.get("password_env") or "",
            "block_ports": _ports_text(s.get("block_ports")), "country": _country_text(s.get("country")),
        })
    bc = raw.get("block_check") or {}
    ap = raw.get("appearance") or {}
    return {
        "servers": servers,
        "appearance": appearance_public(ap),
        "countries": [{"code": c, "name": n} for c, n in theme.known_countries()],
        "interval": int(raw.get("interval", 60)),
        "block_check": {"enabled": bool(bc.get("enabled", True)),
                        "interval_hours": float(bc.get("interval_hours", 6))},
        "ru_risk_pct": _risk_pct_view(raw.get("ru_risk_pct", 20)),
        "telegram": {"chat_id": str(tg.get("chat_id") or ""),
                     "has_token": bool(tg.get("token") or tg.get("token_enc"))},
        "cascade": _cascade_view(raw),
    }



def appearance_public(ap: dict) -> dict:
    """То, что можно отдать в браузер: анимации, GeoIP и ручная героиня (код или пусто)."""
    try:
        override = theme.normalize_theme_override((ap or {}).get("theme_override", ""))
    except ValueError:
        override = ""
    return {"animations": bool((ap or {}).get("animations", True)),
            "geoip": bool((ap or {}).get("geoip", False)),
            "theme_override": override}


def _cascade_view(raw: dict) -> dict:
    import cascade
    names = [s.get("name") for s in (raw.get("servers") or []) if s.get("name")]
    return cascade.public_view(cascade.parse_cascade(raw, names, strict=False))


def _apply_cascade(raw: dict, payload: dict, names: set) -> dict:
    """Если в payload нет cascade — оставляем прежнюю секцию (или ничего)."""
    import cascade
    if "cascade" not in payload:
        return raw.get("cascade") if isinstance(raw.get("cascade"), dict) else None
    cfg = cascade.parse_cascade(payload, names, strict=True)
    return cascade.to_raw(cfg)


def _backup_body(raw: dict) -> dict:
    """То, что уезжает в зашифрованный файл. Вызывающий код этот словарь не логирует."""
    servers = []
    for s in raw.get("servers") or []:
        item = {}
        for key in ("name", "host", "port", "user", "key_path", "notes", "block_ports", "country",
                    "docker_cmd", "timeout", "block_sni"):
            if s.get(key) not in (None, ""):
                item[key] = s.get(key)
        pw = s.get("password")
        if s.get("password_enc"):
            try:
                pw = secrets_store.unprotect(str(s["password_enc"]))
            except Exception:
                pw = None
        if pw:
            item["password"] = pw
        servers.append(item)
    return {
        "servers": servers,
        "interval": raw.get("interval", 60),
        "ru_risk_pct": raw.get("ru_risk_pct", 20),
        "clients": raw.get("clients") or {},
        "appearance": raw.get("appearance") or {},
        "block_check": raw.get("block_check") or {},
    }


def _risk_pct_view(value) -> float:
    try:
        pct = float(value)
    except (TypeError, ValueError):
        return 20.0
    return min(100.0, max(1.0, pct))


def _country_text(value) -> str:
    try:
        return theme.normalize_country(value)
    except ValueError:
        return ""


def _ports_text(value) -> str:
    import amnezia_monitor as am
    try:
        return ", ".join(f"{p}/{proto}" for p, proto in am.parse_port_list(value))
    except ValueError:
        return str(value or "")


def _secret_fields(secret: str, plain_key: str, enc_key: str) -> dict:
    if secrets_store.IS_WINDOWS:
        return {enc_key: secrets_store.protect(secret)}
    return {plain_key: secret}                   # вне Windows: открытым текстом + chmod 600


def validate_server(s: dict) -> dict:
    name = str(s.get("name") or "").strip()
    host = str(s.get("host") or "").strip()
    user = str(s.get("user") or "root").strip()
    if not NAME_RE.match(name) or name.lower() == "settings":
        raise SettingsError("Имя сервера: 1–40 символов (буквы, цифры, пробел, . _ -)")
    if not HOST_RE.match(host):
        raise SettingsError(f"{name}: укажите IP-адрес или домен сервера")
    try:
        port = int(s.get("port") or 22)
    except (TypeError, ValueError):
        raise SettingsError(f"{name}: порт должен быть числом")
    if not 1 <= port <= 65535:
        raise SettingsError(f"{name}: порт 1–65535")
    if not USER_RE.match(user):
        raise SettingsError(f"{name}: недопустимое имя пользователя SSH")
    key_path = str(s.get("key_path") or "").strip()
    notes = str(s.get("notes") or "").strip()[:200]
    if len(str(s.get("password") or "")) > 256:
        raise SettingsError(f"{name}: слишком длинный пароль")
    import amnezia_monitor as am
    raw_ports = str(s.get("block_ports") or "").strip()[:300]
    try:
        ports = am.parse_port_list(raw_ports)
    except ValueError as e:
        raise SettingsError(f"{name}: порты для проверки блокировок — {e}")
    if len(ports) > 12:
        raise SettingsError(f"{name}: не больше 12 дополнительных портов для проверки блокировок")
    try:
        country = theme.normalize_country(s.get("country"))
    except ValueError as e:
        raise SettingsError(f"{name}: {e}")
    return {"name": name, "host": host, "port": port, "user": user, "key_path": key_path, "notes": notes,
            "block_ports": ", ".join(f"{p}/{proto}" for p, proto in ports), "country": country}


def apply_update(raw: dict, payload: dict) -> dict:
    """Новый raw-конфиг из payload браузера. Пароли: пусто = оставить прежний (по orig_name)."""
    old = {s.get("name"): s for s in raw.get("servers") or []}
    servers, names = [], set()
    for item in payload.get("servers") or []:
        v = validate_server(item)
        if v["name"] in names:
            raise SettingsError(f"Повтор имени сервера: {v['name']}")
        names.add(v["name"])
        entry = {"name": v["name"], "host": v["host"], "port": v["port"], "user": v["user"]}
        prev = old.get(item.get("orig_name") or v["name"]) or {}
        pw = str(item.get("password") or "")
        if pw:
            entry.update(_secret_fields(pw, "password", "password_enc"))
        elif not item.get("clear_password"):
            for k in ("password_enc", "password", "password_env"):
                if prev.get(k):
                    entry[k] = prev[k]
        if v["key_path"]:
            entry["key_path"] = v["key_path"]
        if v["notes"]:
            entry["notes"] = v["notes"]
        if v["block_ports"]:
            entry["block_ports"] = v["block_ports"]
        country = v["country"] if "country" in item else _country_text(prev.get("country"))
        if country:
            entry["country"] = country
        for k in ("docker_cmd", "timeout", "block_sni"):        # расширенные поля, заданные вручную, сохраняем
            if prev.get(k) is not None:
                entry[k] = prev[k]
        servers.append(entry)
    new = {k: v for k, v in raw.items() if k not in ("servers", "interval", "telegram")}
    if "block_check" in payload:
        bc_in = payload.get("block_check") or {}
        try:
            hours = float(bc_in.get("interval_hours", 6))
        except (TypeError, ValueError):
            raise SettingsError("Период проверки блокировок должен быть числом часов")
        if not 1 <= hours <= 168:
            raise SettingsError("Период проверки блокировок: от 1 до 168 часов")
        new["block_check"] = {"enabled": bool(bc_in.get("enabled", True)),
                              "interval_hours": int(hours) if float(hours).is_integer() else hours}
    try:
        interval = int(payload.get("interval", raw.get("interval", 60)))
    except (TypeError, ValueError):
        raise SettingsError("Интервал опроса должен быть числом")
    if not MIN_INTERVAL <= interval <= MAX_INTERVAL:
        raise SettingsError(f"Интервал опроса: от {MIN_INTERVAL} до {MAX_INTERVAL} секунд")
    new["interval"] = interval
    if "ru_risk_pct" in payload:
        new["ru_risk_pct"] = _risk_pct_view(payload.get("ru_risk_pct"))
    tg_old, tg_in = raw.get("telegram") or {}, payload.get("telegram") or {}
    tg = {}
    chat = str(tg_in.get("chat_id", tg_old.get("chat_id") or "")).strip()
    if chat:
        if not re.match(r"^-?\d{1,20}$|^@\w{4,64}$", chat):
            raise SettingsError("Telegram chat id: число (например 123456789) или @канал")
        tg["chat_id"] = chat
    token = str(tg_in.get("token") or "").strip()
    if token:
        if not re.match(r"^\d{5,15}:[\w-]{20,80}$", token):
            raise SettingsError("Токен Telegram выглядит неверно (формат 123456:ABC...)")
        tg.update(_secret_fields(token, "token", "token_enc"))
    elif not tg_in.get("clear_token"):
        for k in ("token_enc", "token"):
            if tg_old.get(k):
                tg[k] = tg_old[k]
    for k in ("token_env", "chat_id_env"):
        if tg_old.get(k):
            tg[k] = tg_old[k]
    if tg:
        new["telegram"] = tg
    new["servers"] = servers
    try:
        cas = _apply_cascade(raw, payload, names)
    except Exception as e:
        import cascade
        if isinstance(e, cascade.CascadeError):
            raise SettingsError(str(e))
        raise
    if cas is not None:
        new["cascade"] = cas
    elif "cascade" in new:
        new.pop("cascade", None)
    return new


def server_for_test(raw: dict, item: dict):
    """ServerCfg для «Проверить подключение» из формы (пароль пустой -> сохранённый)."""
    import amnezia_monitor as am
    v = validate_server(item)
    pw = str(item.get("password") or "") or None
    if pw is None and not item.get("clear_password"):
        prev = {s.get("name"): s for s in raw.get("servers") or []}.get(item.get("orig_name") or v["name"]) or {}
        if prev.get("password_enc"):
            pw = secrets_store.unprotect(str(prev["password_enc"]))
        elif prev.get("password"):
            pw = str(prev["password"])
        elif prev.get("password_env"):
            pw = os.environ.get(str(prev["password_env"]))
    return am.ServerCfg(name=v["name"], host=v["host"], port=v["port"], user=v["user"],
                        key_path=os.path.expanduser(v["key_path"]) if v["key_path"] else None,
                        password=pw, timeout=20)


def _ssh_error_text(e: Exception) -> str:
    n = type(e).__name__
    if n == "HostKeyMismatch":
        if getattr(e, "type_changed", False):
            return "сервер показал ключ другого типа, чем сохранённый — вход остановлен до отправки пароля"
        return "ключ сервера не совпадает с сохранённым — вход остановлен до отправки пароля"
    if n == "BadHostKeyException":
        return "ключ сервера не совпадает с сохранённым"
    if n == "AuthenticationException" or n == "BadAuthenticationType":
        return "SSH отклонил вход: неверный пользователь, пароль или ключ"
    if n in ("NoValidConnectionsError",) or isinstance(e, ConnectionRefusedError):
        return "соединение отклонено"
    if isinstance(e, (socket.timeout, TimeoutError)):
        return "таймаут"
    if isinstance(e, (ConnectionResetError, EOFError, BrokenPipeError)):
        return "сервер оборвал соединение — проверьте, что это SSH-порт и что IP не заблокирован (fail2ban)"
    if isinstance(e, FileNotFoundError):
        return "файл ключа не найден"
    if n == "SSHException":
        return "ошибка SSH (" + str(e)[:120] + ")"
    if n == "PasswordRequiredException":
        return "ключ защищён паролем — используйте ключ без пароля или вход по паролю"
    return n


def test_connection(srv, runner_factory=None, tcp=None) -> dict:
    """Только чтение: TCP до SSH-порта, вход по SSH, `docker ps`. Ничего не меняет на сервере."""
    import amnezia_monitor as am
    tcp = tcp or am.tcp_latency
    steps = []
    ms = tcp(srv.host, srv.port, 5.0)
    steps.append({"step": f"TCP {srv.host}:{srv.port}", "ok": ms is not None,
                  "detail": f"{ms} мс" if ms is not None else "порт недоступен (сервер выключен, неверный адрес/порт или фаервол)"})
    if ms is None:
        return {"ok": False, "steps": steps}
    if not srv.password and not srv.key_path:
        steps.append({"step": "Вход по SSH", "ok": False, "detail": "не задан ни пароль, ни ключ"})
        return {"ok": False, "steps": steps}
    runner = None
    try:
        t0 = time.monotonic()
        runner = (runner_factory or am.SSHRunner)(srv)
        steps.append({"step": f"Вход по SSH ({srv.user})", "ok": True,
                      "detail": f"{round((time.monotonic() - t0) * 1000)} мс"})
    except Exception as e:
        steps.append({"step": f"Вход по SSH ({srv.user})", "ok": False, "detail": _ssh_error_text(e)})
        res = {"ok": False, "steps": steps}
        if type(e).__name__ == "HostKeyMismatch":
            res["hostkey"] = e.as_dict()
        return res
    try:
        cmd = am.READ_ONLY_COMMANDS["docker_ps"].format(docker=srv.docker_cmd)
        rc, out, err = runner.run(cmd)
        if rc != 0 and srv.docker_cmd == "docker":
            rc, out, err = runner.run(am.READ_ONLY_COMMANDS["docker_ps"].format(docker="sudo -n docker"))
        if rc == 0:
            amn = [c["name"] + ("" if c["up"] else " (остановлен)") for c in am.parse_docker_ps(out)]
            steps.append({"step": "docker ps", "ok": True,
                          "detail": ("контейнеры Amnezia: " + ", ".join(amn)) if amn
                          else "Docker доступен, но контейнеров Amnezia не найдено"})
        else:
            steps.append({"step": "docker ps", "ok": False,
                          "detail": "нет доступа к Docker (нужен root или группа docker): " + (err.strip()[:120] or f"код {rc}")})
    except Exception as e:
        steps.append({"step": "docker ps", "ok": False, "detail": type(e).__name__})
    finally:
        try:
            runner.close()
        except Exception:
            pass
    return {"ok": all(s["ok"] for s in steps), "steps": steps}


class SettingsContext:
    """Всё, что нужно HTTP-обработчику для страницы настроек (только в режиме приложения)."""

    def __init__(self, config_path, token: str, data_dir: str = "", on_saved=None, on_quit=None,
                 runner_factory=None, tcp=None, app_mode: bool = True, dns_remote_factory=None,
                 hostkey_fetch=None, blocks=None, on_appearance=None, updates=None, open_url=None):
        self.config_path = str(config_path)
        self.token = token
        self.data_dir = data_dir
        self.on_saved = on_saved
        self.on_quit = on_quit
        self.runner_factory = runner_factory
        self.tcp = tcp
        self.app_mode = app_mode
        self.dns_remote_factory = dns_remote_factory
        self.hostkey_fetch = hostkey_fetch
        self.blocks = blocks          # blockcheck.BlockChecker (режим приложения)
        self.on_appearance = on_appearance
        self.updates = updates        # updater.UpdateManager (режим приложения)
        self.open_url = open_url      # открыть страницу релиза в браузере (подменяется в тестах)

    def get(self) -> dict:
        v = public_view(read_raw(self.config_path))
        v.update({"data_dir": self.data_dir, "config_path": self.config_path,
                  "encryption": "DPAPI (текущий пользователь Windows)" if secrets_store.IS_WINDOWS
                  else "нет (файл с правами 600)", "can_quit": bool(self.on_quit),
                  "version": __version__, "updates": self.updates is not None})
        return v

    def save(self, payload: dict) -> dict:
        new = apply_update(read_raw(self.config_path), payload)
        write_raw(self.config_path, new)
        if self.on_saved:
            self.on_saved()
        return self.get()

    def export_backup(self, payload: dict) -> dict:
        """Зашифрованный файл настроек. В ответе только шифртекст, не пароли."""
        import settings_backup
        phrase = str((payload or {}).get("passphrase") or "")
        doc = settings_backup.seal(_backup_body(read_raw(self.config_path)), phrase)
        text = settings_backup.dumps(doc)
        qr = None
        if len(text) <= 800:
            try:
                import segno
                qr = segno.make(text, error="m").svg_inline(scale=3)
            except Exception:
                qr = None
        return {"ok": True, "text": text, "filename": "amnezia-monitor.amzbackup", "qr": qr}

    def import_backup(self, payload: dict) -> dict:
        import settings_backup
        phrase = str((payload or {}).get("passphrase") or "")
        raw_doc = (payload or {}).get("backup")
        if not isinstance(raw_doc, dict):
            raw_doc = settings_backup.loads(str((payload or {}).get("text") or ""))
        data = settings_backup.open_backup(raw_doc, phrase)
        raw = read_raw(self.config_path)
        servers = []
        names = set()
        for item in data.get("servers") or []:
            if not isinstance(item, dict):
                continue
            v = validate_server(item)
            if v["name"] in names:
                raise SettingsError(f"Повтор имени сервера: {v['name']}")
            names.add(v["name"])
            entry = {"name": v["name"], "host": v["host"], "port": v["port"], "user": v["user"]}
            pw = str(item.get("password") or "")
            if pw:
                entry.update(_secret_fields(pw, "password", "password_enc"))
            if v["key_path"]:
                entry["key_path"] = v["key_path"]
            if v["notes"]:
                entry["notes"] = v["notes"]
            if v["block_ports"]:
                entry["block_ports"] = v["block_ports"]
            if v["country"]:
                entry["country"] = v["country"]
            servers.append(entry)
        raw["servers"] = servers
        try:
            interval = int(data.get("interval", raw.get("interval", 60)))
        except (TypeError, ValueError):
            interval = int(raw.get("interval", 60))
        raw["interval"] = interval
        if "ru_risk_pct" in data:
            raw["ru_risk_pct"] = _risk_pct_view(data.get("ru_risk_pct"))
        if isinstance(data.get("clients"), dict):
            raw["clients"] = {str(k): str(v) for k, v in data["clients"].items()}
        if isinstance(data.get("appearance"), dict):
            raw["appearance"] = data["appearance"]
        if isinstance(data.get("block_check"), dict):
            raw["block_check"] = data["block_check"]
        write_raw(self.config_path, raw)
        if self.on_saved:
            self.on_saved()
        return self.get()

    def ru_watch(self, payload: dict) -> dict:
        """Снимки conntrack. По умолчанию выключено, включается только этой кнопкой."""
        raw = read_raw(self.config_path)
        rw = dict(raw.get("ru_watch") or {})
        if "enabled" not in (payload or {}):
            raise SettingsError("укажите enabled: true или false")
        if not isinstance(payload.get("enabled"), bool):
            raise SettingsError("ru_watch.enabled: ожидается true/false")
        rw["enabled"] = payload["enabled"]
        raw["ru_watch"] = rw
        write_raw(self.config_path, raw)
        if self.on_saved:
            self.on_saved()
        return {"ok": True, "enabled": bool(rw["enabled"])}

    def ru_list(self, payload: dict) -> dict:
        """Скачать публичный список сетей RIPE. Только по кнопке, без данных пользователей."""
        if (payload or {}).get("action") != "download":
            raise SettingsError("неизвестное действие")
        import ru_traffic
        dest = Path(self.data_dir) / "ru-delegated.txt"
        try:
            n = ru_traffic.download_ripe(dest)
        except Exception as e:
            raise SettingsError("не удалось скачать список RIPE: %s" % type(e).__name__)
        return {"ok": True, "networks": n}

    def ru_install(self, payload: dict) -> dict:
        """Поставить conntrack на хост. Только эта кнопка. VPN и контейнеры не трогает."""
        import amnezia_monitor as am
        import conntrack_setup
        import dns_setup
        name = str((payload or {}).get("name") or "").strip()
        cfg = am.load_config(self.config_path, allow_empty=True)
        srv = next((s for s in cfg.servers if s.name == name), None)
        if srv is None:
            raise SettingsError("неизвестный сервер")
        remote = self.dns_remote_factory(srv) if self.dns_remote_factory else dns_setup.connect(srv, self.runner_factory)
        try:
            result = conntrack_setup.install(remote, srv.docker_cmd)
        finally:
            try:
                remote.close()
            except Exception:
                pass
        self._tune_event(name, "Установка conntrack: %s" % result.get("message", ""))
        if not result.get("ok"):
            raise SettingsError(result.get("message") or "установка не прошла")
        return result

    def tune_diagnose(self, _payload: dict = None) -> dict:
        """Только чтение: что уже настроено. Ничего не включает и не ставит."""
        import amnezia_monitor as am
        import host_flows
        import tune_plan
        import ru_traffic
        cfg = am.load_config(self.config_path, allow_empty=True)
        store = am.Store(cfg.db_path)
        try:
            rows = []
            for srv in cfg.servers:
                st = store.get_state("srv:%s" % srv.name, {}) or {}
                rows.append(self._tune_facts(srv, st))
            nets = ru_traffic.load_ripe(str(Path(self.data_dir) / "ru-delegated.txt"))
            raw = read_raw(self.config_path)
            bc = raw.get("block_check") if isinstance(raw.get("block_check"), dict) else {}
            blocks_on = True if not bc else bool(bc.get("enabled", True))
            return tune_plan.facts_to_plan(
                rows, bool(getattr(cfg, "ru_watch", False)), bool(nets.nets), len(nets.nets), blocks_on)
        finally:
            store.db.close()

    def tune_apply(self, payload: dict) -> dict:
        """Выполняет только отмеченные пункты свежего плана. Уже сделанное пропускает."""
        import tune_plan
        plan = self.tune_diagnose({})
        steps = tune_plan.steps_from_choice(
            plan, (payload or {}).get("servers") or {}, (payload or {}).get("global") or [])
        results = tune_plan.execute(steps, self._tune_action, self._tune_event)
        return {"ok": True, "results": results}

    def _tune_facts(self, srv, state: dict) -> dict:
        import amnezia_monitor as am
        import host_flows
        reachable = bool(state.get("up"))
        dns_on = state.get("dns_status") in ("ok", "empty")
        method = state.get("ru_method") or ""
        conntrack_ok = method in ("host_conntrack", "proc")
        conntrack_missing = method in ("", "none", "tcpdump") or bool(state.get("ru_install"))
        error = ""
        if not reachable:
            return {"name": srv.name, "reachable": False, "dns_on": False, "conntrack_ok": False,
                    "conntrack_missing": False, "error": "нет свежего успешного опроса"}
        if not self.runner_factory:
            return {"name": srv.name, "reachable": True, "dns_on": dns_on, "conntrack_ok": conntrack_ok,
                    "conntrack_missing": conntrack_missing and not conntrack_ok, "error": error}
        runner = None
        try:
            runner = self.runner_factory(srv)
            rc, ps, _err = runner.run(am.READ_ONLY_COMMANDS["docker_ps"].format(docker=srv.docker_cmd))
            saw_ok = False
            saw_missing = False
            notes = []
            for c in am.parse_docker_ps(ps if rc == 0 else ""):
                if c["type"] not in am.WG_TYPES or not c["up"]:
                    continue
                info = host_flows.probe(runner.run, srv.docker_cmd, c["name"], "awg0")
                if info.get("note"):
                    notes.append(info["note"])
                if info.get("method") in ("host_conntrack", "proc"):
                    saw_ok = True
                if info.get("conntrack_missing") or info.get("install"):
                    saw_missing = True
            if notes or saw_ok or saw_missing:
                conntrack_ok = saw_ok
                conntrack_missing = saw_missing and not saw_ok
                error = " ".join(notes)[:300]
        except Exception as e:
            error = type(e).__name__
        finally:
            if runner is not None:
                try:
                    runner.close()
                except Exception:
                    pass
        try:
            import dns_setup
            remote = self.dns_remote_factory(srv) if self.dns_remote_factory else dns_setup.connect(srv, self.runner_factory)
            try:
                info = dns_setup.inspect(remote, getattr(srv, "docker_cmd", None) or "docker")
                if "enabled" in info:
                    dns_on = bool(info.get("enabled"))
            finally:
                try:
                    remote.close()
                except Exception:
                    pass
        except Exception:
            pass
        return {"name": srv.name, "reachable": True, "dns_on": dns_on, "conntrack_ok": conntrack_ok,
                "conntrack_missing": conntrack_missing, "error": error}

    def _tune_action(self, step: dict) -> None:
        import dns_setup
        item = step["id"]
        if item == "dns":
            import amnezia_monitor as am
            cfg = am.load_config(self.config_path, allow_empty=True)
            srv = next((s for s in cfg.servers if s.name == step.get("server")), None)
            if srv is None:
                raise SettingsError("неизвестный сервер")
            remote = self.dns_remote_factory(srv) if self.dns_remote_factory else None
            result = dns_setup.run_for_server(srv, "enable", runner_factory=self.runner_factory, remote=remote)
            if not result.get("ok"):
                raise SettingsError(result.get("message") or "журнал не включился")
            return
        if item == "conntrack":
            self.ru_install({"name": step.get("server")})
            return
        if item == "watch":
            self.ru_watch({"enabled": True})
            return
        if item == "ru_list":
            self.ru_list({"action": "download"})
            return
        if item == "blocks":
            raw = read_raw(self.config_path)
            bc = dict(raw.get("block_check") or {})
            bc["enabled"] = True
            if "interval_hours" not in bc:
                bc["interval_hours"] = 6
            raw["block_check"] = bc
            write_raw(self.config_path, raw)
            if self.on_saved:
                self.on_saved()
            return
        raise SettingsError("неизвестный пункт")

    def _tune_event(self, server: str, message: str) -> None:
        import time
        import amnezia_monitor as am
        text = (message or "").replace("\n", " ")[:300]
        if not text:
            return
        cfg = am.load_config(self.config_path, allow_empty=True)
        store = am.Store(cfg.db_path)
        try:
            store.add_event(time.time(), server or "панель", "tune", "донастройка", text)
            store.commit()
        finally:
            store.db.close()

    def appearance(self, payload: dict) -> dict:
        """Оформление панели: анимации, GeoIP и ручная героиня. Только раздел appearance."""
        raw = read_raw(self.config_path)
        ap = dict(raw.get("appearance") or {})
        for k in ("animations", "geoip"):
            if k in payload:
                if not isinstance(payload[k], bool):
                    raise SettingsError(f"appearance.{k}: ожидается true/false")
                ap[k] = payload[k]
        if "theme_override" in payload:
            if not isinstance(payload.get("theme_override"), str):
                raise SettingsError("appearance.theme_override: ожидается строка")
            override = theme.normalize_theme_override(payload.get("theme_override"))
            if override:
                ap["theme_override"] = override
            else:
                ap.pop("theme_override", None)
        raw["appearance"] = ap
        write_raw(self.config_path, raw)
        if self.on_appearance:          # перечитать конфиг без внеочередного опроса серверов
            self.on_appearance()
        return {"ok": True, "appearance": appearance_public(ap)}

    def test(self, payload: dict) -> dict:
        srv = server_for_test(read_raw(self.config_path), payload.get("server") or {})
        return test_connection(srv, self.runner_factory, self.tcp)

    def trust_hostkey(self, payload: dict) -> dict:
        """«Доверять новому ключу»: только после явного подтверждения и сверки отпечатка."""
        import hostkeys
        p = payload or {}
        host = str(p.get("host") or "").strip()
        try:
            port = int(p.get("port") or 22)
        except (TypeError, ValueError):
            raise SettingsError("неверный порт")
        if not host or not HOST_RE.match(host) or not (1 <= port <= 65535):
            raise SettingsError("неверный адрес сервера")
        try:
            return hostkeys.trust_new_key(host, port, str(p.get("fingerprint") or ""),
                                          confirmed=p.get("confirm") is True,
                                          **({"fetch": self.hostkey_fetch} if self.hostkey_fetch else {}))
        except hostkeys.TrustError as e:
            raise SettingsError(str(e))
        except OSError:
            raise SettingsError("сервер недоступен — ключ не заменён")

    def block_check(self, payload: dict) -> dict:
        """«Проверить сейчас»: внешние проверки портов, на сервер не входит. Кулдаун 30 минут."""
        if self.blocks is None:
            raise SettingsError("проверка блокировок доступна только в режиме приложения")
        name = str((payload or {}).get("name") or "").strip()
        try:
            return self.blocks.start(name)
        except ValueError as e:
            raise SettingsError(str(e))

    def block_local(self, payload: dict) -> dict:
        """Ручная проверка только с этого ПК: сразу, без кулдауна (антидребезг 10 с), без check-host.
        payload: {"name": сервер, "port": номер (необязательно), "proto": "tcp"/"tls"/"udp"}."""
        if self.blocks is None:
            raise SettingsError("проверка блокировок доступна только в режиме приложения")
        p = payload or {}
        name = str(p.get("name") or "").strip()
        port = p.get("port")
        if port not in (None, ""):
            try:
                port = int(port)
            except (TypeError, ValueError):
                raise SettingsError("неверный порт")
            if not 1 <= port <= 65535:
                raise SettingsError("неверный порт")
        else:
            port = None
        proto = str(p.get("proto") or "tcp").strip().lower()
        if proto not in ("tcp", "tls", "udp"):
            raise SettingsError("неверный протокол")
        try:
            return self.blocks.local_check(name, port, proto)
        except ValueError as e:
            raise SettingsError(str(e))

    def dns_log(self, payload: dict) -> dict:
        """Включить / проверить / выключить DNS-журнал на уже сохранённом сервере."""
        import amnezia_monitor as am
        import dns_setup
        name = str((payload or {}).get("name") or "").strip()
        action = str((payload or {}).get("action") or "").strip()
        if action not in ("enable", "disable", "check"):
            raise SettingsError("действие: enable, disable или check")
        cfg = am.load_config(self.config_path, allow_empty=True)
        srv = next((s for s in cfg.servers if s.name == name), None)
        if srv is None:
            raise SettingsError("неизвестный сервер")
        remote = self.dns_remote_factory(srv) if self.dns_remote_factory else None
        return dns_setup.run_for_server(srv, action, runner_factory=self.runner_factory, remote=remote)

    def cascade_import(self, payload: dict) -> dict:
        """Просмотр топологии из локальной базы Cascade Control. Настройки не сохраняет."""
        import cascade
        raw = read_raw(self.config_path)
        servers = [{"name": s.get("name"), "host": s.get("host")} for s in raw.get("servers") or []]
        path = str((payload or {}).get("path") or "").strip() or None
        try:
            return cascade.import_topology(path, servers)
        except cascade.CascadeError as e:
            raise SettingsError(str(e))

    def update_action(self, action: str, payload: dict) -> dict:
        """Обновление программы с GitHub. Установка — только по явному нажатию (download → restart)."""
        import updater
        up = self.updates
        if up is None:
            raise SettingsError("обновление доступно только в режиме приложения")
        try:
            if action == "check":
                return up.check(manual=True)
            if action == "download":                      # нажатие «Обновить»
                return up.start_download()
            if action == "restart":                       # нажатие «Перезапустить и установить»
                up.restart_now()
                return up.status()
            if action == "skip":
                ver = str((payload or {}).get("version") or "")
                up.skip(ver) if ver else up.unskip()            # пустая версия = снова показывать
                return up.status()
            if action == "settings":
                if not isinstance((payload or {}).get("auto_check"), bool):
                    raise SettingsError("auto_check: ожидается true/false")
                up.set_auto_check(payload["auto_check"])
                return up.status()
            if action == "ack":
                up.ack_result()
                return up.status()
            if action == "open":
                rel = up.release
                if not rel or not updater.release_page_ok(rel.page_url, up.src):
                    raise SettingsError("страница релиза неизвестна: сначала проверьте обновления")
                (self.open_url or __import__("webbrowser").open)(rel.page_url)
                return up.status()
        except updater.UpdateError as e:
            raise SettingsError(str(e))
        raise SettingsError("неизвестное действие")
