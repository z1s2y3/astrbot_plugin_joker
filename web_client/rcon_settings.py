"""Named SCUM connections edited together with the group's RCON policy."""

from __future__ import annotations

import re
from uuid import uuid4

from .ai_secrets import redact_ai_settings, store_ai_settings
from .feature_schema import FEATURE_BY_KEY, RCON_ENDPOINT_FIELDS, RCON_SIGNIN_FIELDS, RCON_ROUTES, parse_field_value
from .rcon_draw_config import draw_modules_for_view


def _connections(settings: dict) -> list[dict]:
    rows = settings.get("connections")
    if not isinstance(rows, list):
        if not any(settings.get(key) for key in ("rcon_ip", "rcon_port", "api_key", "api_key_ciphertext", "use_https")):
            return []
        # The original single endpoint keeps a stable ID until its first save.
        rows = [dict(settings, id="primary", name="主服务器")]
    return [
        {
            "id": row["id"],
            "name": row.get("name", ""),
            "rcon_ip": str(row.get("rcon_ip") or ""),
            "rcon_port": str(row.get("rcon_port") or ""),
            "use_https": row.get("use_https") in (True, "true", "on", "1"),
            **{key: row[key] for key in ("api_key", "api_key_ciphertext") if key in row},
        }
        for row in rows if isinstance(row, dict) and isinstance(row.get("id"), str)
    ]


def rcon_for_view(settings: dict) -> dict:
    rows = _connections(settings)
    return {
        "connections": [redact_ai_settings(row) for row in rows],
        "connections_version": settings.get("connections_version", ""),
        "default_connection": settings.get("default_connection", rows[0]["id"] if rows else ""),
        "draw_modules": draw_modules_for_view(settings),
        **{key: settings.get(key, "") for key in RCON_ROUTES},
    }


def parse_rcon_form(form) -> dict:
    fields = FEATURE_BY_KEY["rcon"].fields
    ids = form.getlist("connection_id")
    if len(ids) != len(set(ids)) or any(
        not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", identity) for identity in ids
    ):
        raise ValueError("连接标识无效或重复，请重新添加。")
    rows = []
    names = set()
    for index, identity in enumerate(ids, 1):
        prefix = f"connection.{identity}."
        name = str(form.get(prefix + "name", "")).strip()
        if not name or len(name) > 40 or not name.isprintable() or name.casefold() in names:
            raise ValueError(f"第 {index} 条连接的名称须为 1–40 个字，且不能重复。")
        names.add(name.casefold())
        row = {"id": identity, "name": name}
        for field in fields:
            if field.key in RCON_ENDPOINT_FIELDS:
                key = prefix + field.key
                try:
                    row[field.key] = parse_field_value(field, form.get(key), key in form)
                except ValueError as exc:
                    raise ValueError(f"「{name}」{exc}") from None
        if row["api_key"] and row["clear_api_key"]:
            raise ValueError(f"「{name}」请在填写新密钥和清除密钥中选择一项。")
        rows.append(row)
    if form.get("test_connection") == "1":
        if len(rows) != 1:
            raise ValueError("请一次测试一条连接。")
        return {"connections": rows}
    values = {
        field.key: parse_field_value(field, form.get(field.key), field.key in form)
        for field in fields if field.key not in RCON_ENDPOINT_FIELDS and field.key not in RCON_SIGNIN_FIELDS
    }
    values["connections"] = rows
    values["connections_version"] = form.get("connections_version", "")
    values["default_connection"] = form.get("default_connection", "")
    for key in RCON_ROUTES:
        values[key] = form.get(key, "")
    return values


def rcon_probe(values: dict, previous: dict) -> dict:
    if "connections" not in values:
        return store_ai_settings(values, previous, encrypt=False)
    row = values["connections"][0]
    old = next((item for item in _connections(previous) if item["id"] == row["id"]), {})
    return store_ai_settings(row, old, encrypt=False)


def store_rcon_settings(values: dict, previous: dict, *, encrypt: bool) -> dict:
    if "connections" not in values:
        if "connections" in previous:
            raise ValueError("本群已使用多连接配置，请刷新页面后再保存。")
        result = store_ai_settings(values, previous, encrypt=encrypt)
        result["authorized"] = previous.get("authorized") is True
        if result["enabled"] and not all(result.get(key) for key in ("rcon_ip", "rcon_port", "api_key_configured")):
            raise ValueError("启用通联需要 IP、端口和 API Key。更换地址或协议后请重新填写密钥。")
        return result

    old = {row["id"]: row for row in _connections(previous)}
    rows = {}
    for row in values["connections"]:
        identity = row["id"]
        prior = old.get(identity, {})
        saved = store_ai_settings(row, prior, encrypt=encrypt)
        had_key = prior.get("api_key") or prior.get("api_key_ciphertext")
        if had_key and not saved["api_key_configured"] and not row["clear_api_key"]:
            raise ValueError(f"「{row['name']}」地址或协议已变更，请重新填写密钥或勾选清除密钥。")
        rows[identity] = saved
    default = values["default_connection"]
    if (rows or values["enabled"] or default) and default not in rows:
        raise ValueError("请选择本群的默认连接。")
    for key, label in RCON_ROUTES.items():
        if values[key] and values[key] not in rows:
            raise ValueError(f"请为「{label}」重新选择连接。")
    if values["enabled"]:
        used = {default} | {values[key] for key in RCON_ROUTES if values[key]}
        for identity in used:
            row = rows[identity]
            if not all(row.get(key) for key in ("rcon_ip", "rcon_port", "api_key_configured")):
                raise ValueError(f"启用通联前，请为「{row['name']}」填写 IP、端口和 API Key。")

    # Older workers read the flat endpoint. Mirror only the selected default.
    selected = rows.get(default, {})
    secret = "api_key_ciphertext" if encrypt else "api_key"
    result = {
        **values,
        # The platform administrator controls this entitlement separately
        # from the group-owned RCON connection settings.
        "authorized": previous.get("authorized") is True,
        "connections": list(rows.values()),
        "connections_version": previous.get("connections_version", ""),
        "rcon_ip": selected.get("rcon_ip", ""),
        "rcon_port": selected.get("rcon_port", ""),
        "use_https": selected.get("use_https", False),
        "api_key_configured": selected.get("api_key_configured", False),
        secret: selected.get(secret, ""),
    }
    # A retried POST may already have succeeded. Only new edits need a fresh version.
    if all(previous.get(key) == value for key, value in result.items()):
        return result
    if values["connections_version"] != result["connections_version"]:
        raise ValueError("RCON 配置已在其他页面更新，请刷新后核对连接再保存。")
    result["connections_version"] = uuid4().hex
    return result
