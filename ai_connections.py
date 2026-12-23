"""Named model connections shared by the portal and group worker."""

from __future__ import annotations

import json
import re

try:
    from .ai_providers import api_identity, validate_api_key, validate_model_name
except ImportError:
    from ai_providers import api_identity, validate_api_key, validate_model_name


def validate_connections(value: object) -> list[dict]:
    if isinstance(value, str):
        if len(value) > 52000:
            raise ValueError("模型接口设置内容过长。")
        try:
            value = json.loads(value or "[]")
        except ValueError as exc:
            raise ValueError("模型接口设置格式无效。") from exc
    if not isinstance(value, list) or len(value) > 12:
        raise ValueError("最多添加 12 个模型接口。")
    result, ids, names = [], set(), set()
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("模型接口设置格式无效。")
        identity = str(item.get("id", "") or "").strip()
        name = str(item.get("name", "") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", identity) or identity in ids:
            raise ValueError("模型接口标识无效或重复，请重新添加。")
        if (
            not name
            or len(name) > 40
            or name.casefold() in names
            or any(ord(c) < 32 for c in name)
        ):
            raise ValueError("接口名称须为 1–40 个字，且不能重复。")
        kind, url = api_identity(item)
        result.append(
            {
                "id": identity,
                "name": name,
                "api_type": kind,
                "base_url": url,
                "model": validate_model_name(item.get("model", ""), kind),
                "api_key": validate_api_key(item.get("api_key", "")),
                "clear_api_key": item.get("clear_api_key") is True,
            }
        )
        ids.add(identity)
        names.add(name.casefold())
    return result


def resolve_connection(settings: dict, identity: str = "") -> dict:
    result = dict(settings)
    selected = identity or str(settings.get("default_connection", "") or "")
    if not selected:
        return result
    connection = next(
        (
            item
            for item in settings.get("connections", [])
            if item.get("id") == selected
        ),
        None,
    )
    if connection is None:
        raise ValueError("角色使用的模型接口已删除，请重新选择接口。")
    for key in ("api_type", "base_url", "model", "api_key"):
        result[key] = connection.get(key, "")
    result["api_key_configured"] = bool(
        connection.get("api_key_configured") or connection.get("api_key")
    )
    # A named connection must never inherit another destination's credentials.
    result["named_connection"] = True
    return result
