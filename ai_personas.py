"""Validated group personas shared by the configuration portal and worker."""

from __future__ import annotations

import json
import re

try:
    from .ai_connections import resolve_connection
    from .ai_providers import validate_model_name
except ImportError:
    from ai_connections import resolve_connection
    from ai_providers import validate_model_name


PERSONA_PRESETS = (
    {
        "id": "lady",
        "name": "淑女",
        "model": "",
        "system_prompt": "你说话温柔、有礼，像一位自然亲切的淑女。简洁回答，少用表情，不刻意撒娇。",
    },
    {
        "id": "hothead",
        "name": "暴脾气",
        "model": "",
        "system_prompt": "你性子急、说话直爽，带一点幽默的吐槽。回答简洁、有帮助，不辱骂或威胁用户。",
    },
    {
        "id": "helper",
        "name": "实用助手",
        "model": "",
        "system_prompt": "用简洁的中文直接回答问题。需要操作时给出具体步骤，不添加客套话。",
    },
)


def validate_personas(value: object, api_type: str = "ollama") -> list[dict]:
    if isinstance(value, str):
        if len(value) > 52000:
            raise ValueError("角色设置内容过长。")
        try:
            value = json.loads(value or "[]")
        except ValueError as exc:
            raise ValueError("角色设置格式无效，请刷新页面后重试。") from exc
    if not isinstance(value, list) or len(value) > 12:
        raise ValueError("最多可设置 12 个 AI 角色。")
    result, ids, names = [], set(), set()
    for item in value:
        if not isinstance(item, dict):
            raise ValueError("角色设置格式无效。")
        identity = str(item.get("id", "") or "").strip()
        name = str(item.get("name", "") or "").strip()
        prompt = str(item.get("system_prompt", "") or "").strip()
        model = str(item.get("model", "") or "").strip()
        if not re.fullmatch(r"[A-Za-z0-9_-]{1,48}", identity) or identity in ids:
            raise ValueError("角色标识无效或重复，请重新添加该角色。")
        if (
            not name
            or len(name) > 20
            or name.casefold() in names
            or name in {"默认", "角色", "切换", "清空"}
            or any(
                char.isspace() or ord(char) < 32 or ord(char) == 127 for char in name
            )
        ):
            raise ValueError(
                "角色名称须为不含空格的 1–20 个字，不能重复或使用保留指令名。"
            )
        if not prompt or len(prompt) > 4000:
            raise ValueError(f"请为角色“{name}”填写提示词，最多 4000 字。")
        if model:
            model = validate_model_name(model, api_type)
        result.append(
            {
                "id": identity,
                "name": name,
                "model": model,
                "system_prompt": prompt,
                "connection_id": str(item.get("connection_id", "") or "").strip(),
            }
        )
        ids.add(identity)
        names.add(name.casefold())
    return result


def validate_persona_settings(settings: dict) -> dict:
    result = dict(settings)
    result["personas"] = validate_personas(result.get("personas", []), "openai")
    default = str(result.get("default_persona", "") or "").strip()
    if default and default not in {item["id"] for item in result["personas"]}:
        raise ValueError("默认角色已不存在，请重新选择。")
    result["default_persona"] = default
    for role in result["personas"]:
        effective = resolve_connection(result, role["connection_id"])
        if role["model"]:
            role["model"] = validate_model_name(
                role["model"], effective.get("api_type", "ollama")
            )
    resolve_connection(result)
    return result
