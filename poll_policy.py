# -*- coding: utf-8 -*-
"""Таймауты SSH, один повтор соединения и сохранение последней удачной карточки.

Чистые функции: их можно проверить без сети и без paramiko.
"""
from __future__ import annotations

CONNECT_S = 20
COMMAND_S = 30
TCP_S = 15


def timeouts(configured) -> tuple:
    """Подключение и команда не короче 20 и 30 с, даже если в файле остался старый timeout: 10."""
    try:
        base = int(configured or 0)
    except (TypeError, ValueError):
        base = 0
    if base < 0:
        base = 0
    return max(base, CONNECT_S), max(base, COMMAND_S)


def is_timeout(exc: BaseException) -> bool:
    name = type(exc).__name__
    if name in ("TimeoutError", "timeout", "CommandTimeout"):
        return True
    text = str(exc).lower()
    return "timed out" in text or "timeout" in text


def is_auth_failure(exc: BaseException) -> bool:
    return type(exc).__name__ in ("AuthenticationException", "BadAuthenticationType", "PasswordRequiredException")


def is_hostkey_failure(exc: BaseException) -> bool:
    return type(exc).__name__ in ("HostKeyMismatch", "BadHostKeyException")


def should_retry(attempt: int, reused: bool, exc: BaseException) -> bool:
    """Один повтор: оборванная сохранённая сессия или таймаут. Неверный пароль и смена ключа не повторяем."""
    if attempt != 0:
        return False
    if is_auth_failure(exc) or is_hostkey_failure(exc):
        return False
    return reused or is_timeout(exc)


def present_poll(latest: dict, previous_ok: dict | None) -> dict:
    """Неудачный опрос не затирает последнюю удачную карточку. Возвращает поля для панели."""
    if latest.get("ssh_ok"):
        return {
            "status": "up",
            "stale": False,
            "stale_error": None,
            "error": latest.get("error"),
            "tcp_ms": latest.get("tcp_ms"),
            "cpu": latest.get("cpu"),
            "mem": latest.get("mem"),
            "peers_online": latest.get("peers_online"),
            "peers_total": latest.get("peers_total"),
            "rx_bps": latest.get("rx_bps"),
            "tx_bps": latest.get("tx_bps"),
            "age_ts": latest.get("ts"),
        }
    if not previous_ok:
        return {
            "status": "down",
            "stale": False,
            "stale_error": None,
            "error": latest.get("error"),
            "tcp_ms": latest.get("tcp_ms"),
            "cpu": None,
            "mem": None,
            "peers_online": None,
            "peers_total": None,
            "rx_bps": None,
            "tx_bps": None,
            "age_ts": latest.get("ts"),
        }
    return {
        "status": "up",
        "stale": True,
        "stale_error": latest.get("error") or "нет свежих данных",
        "error": latest.get("error"),
        "tcp_ms": previous_ok.get("tcp_ms"),
        "cpu": previous_ok.get("cpu"),
        "mem": previous_ok.get("mem"),
        "peers_online": previous_ok.get("peers_online"),
        "peers_total": previous_ok.get("peers_total"),
        "rx_bps": previous_ok.get("rx_bps"),
        "tx_bps": previous_ok.get("tx_bps"),
        "age_ts": previous_ok.get("ts"),
    }
