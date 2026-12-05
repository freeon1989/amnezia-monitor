# -*- coding: utf-8 -*-
"""Установка conntrack на хост. Только по явной кнопке. VPN, NAT и контейнеры не трогает."""
from __future__ import annotations

DETECT = "sh -c 'command -v apt-get || command -v dnf || command -v yum || command -v apk'"
WHO = "id -u"

_PACKAGES = {
    "apt-get": "env DEBIAN_FRONTEND=noninteractive apt-get install -y conntrack",
    "dnf": "dnf install -y conntrack-tools",
    "yum": "yum install -y conntrack-tools",
    "apk": "apk add --no-cache conntrack-tools",
}


def install_command(tool_path: str, as_root: bool) -> str:
    name = (tool_path or "").strip().split("/")[-1]
    if name not in _PACKAGES:
        raise ValueError("неизвестный дистрибутив")
    cmd = _PACKAGES[name]
    if not as_root:
        cmd = "sudo -n " + cmd
    if cmd not in allowed_commands():
        raise ValueError("команда установки не из списка")
    return cmd


def allowed_commands() -> set:
    out = {DETECT, WHO}
    for cmd in _PACKAGES.values():
        out.add(cmd)
        out.add("sudo -n " + cmd)
    return out


def install(remote, docker_cmd: str = "docker") -> dict:
    """remote.run(cmd) -> (rc, text). Лишние команды не отправляются."""
    rc, text = remote.run(DETECT)
    tool = ""
    for line in (text or "").splitlines():
        line = line.strip()
        if line:
            tool = line
    if rc != 0 or not tool:
        return {"ok": False, "message": "На хосте не найден apt-get, dnf, yum или apk. Поставьте conntrack вручную."}
    _rc_id, who = remote.run(WHO)
    as_root = (who or "").strip() == "0"
    try:
        cmd = install_command(tool, as_root)
    except ValueError as e:
        return {"ok": False, "message": str(e)}
    rc, out = remote.run(cmd, timeout=180)
    if rc != 0:
        tail = (out or "").strip().splitlines()[-1:] or ["код %s" % rc]
        return {"ok": False, "message": "Установка не прошла: %s" % tail[0][:200]}
    return {"ok": True, "message": "Пакет conntrack установлен. Конфиг VPN не менялся, контейнеры не перезапускались."}
