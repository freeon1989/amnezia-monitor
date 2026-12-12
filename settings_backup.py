# -*- coding: utf-8 -*-
"""Перенос настроек в зашифрованном файле. Парольная фраза и расшифрованное содержимое не логируются."""
from __future__ import annotations

import base64
import hashlib
import json
import os

import aead_gcm

ITERS = 200_000
MIN_PASS = 8


class BackupError(ValueError):
    pass


def _b64(raw: bytes) -> str:
    return base64.b64encode(raw).decode("ascii")


def _unb64(text: str) -> bytes:
    try:
        return base64.b64decode(text, validate=True)
    except Exception as e:
        raise BackupError("файл резервной копии повреждён") from e


def _key(passphrase: str, salt: bytes) -> bytes:
    return hashlib.pbkdf2_hmac("sha256", passphrase.encode("utf-8"), salt, ITERS, dklen=32)


def seal(payload: dict, passphrase: str, salt: bytes = None, nonce: bytes = None) -> dict:
    if not isinstance(passphrase, str) or len(passphrase) < MIN_PASS:
        raise BackupError("парольная фраза короче 8 символов")
    salt = salt or os.urandom(16)
    nonce = nonce or os.urandom(12)
    if len(salt) != 16 or len(nonce) != 12:
        raise BackupError("неверная соль или nonce")
    plain = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    blob = aead_gcm.seal(_key(passphrase, salt), nonce, plain)
    return {
        "v": 1, "kdf": "pbkdf2-sha256", "iter": ITERS,
        "salt": _b64(salt), "nonce": _b64(nonce), "ct": _b64(blob),
    }


def open_backup(doc: dict, passphrase: str) -> dict:
    if not isinstance(doc, dict) or doc.get("v") != 1 or doc.get("kdf") != "pbkdf2-sha256":
        raise BackupError("это не файл Amnezia Monitor")
    if int(doc.get("iter") or 0) != ITERS:
        raise BackupError("неподдерживаемые параметры шифрования")
    try:
        plain = aead_gcm.open_seal(_key(passphrase, _unb64(doc["salt"])), _unb64(doc["nonce"]), _unb64(doc["ct"]))
        data = json.loads(plain.decode("utf-8"))
    except BackupError:
        raise
    except Exception as e:
        raise BackupError("неверная парольная фраза или файл повреждён") from e
    if not isinstance(data, dict):
        raise BackupError("в файле нет настроек")
    return data


def dumps(doc: dict) -> str:
    return json.dumps(doc, ensure_ascii=False, separators=(",", ":"))


def loads(text: str) -> dict:
    try:
        doc = json.loads(text)
    except Exception as e:
        raise BackupError("файл резервной копии повреждён") from e
    if not isinstance(doc, dict):
        raise BackupError("файл резервной копии повреждён")
    return doc
