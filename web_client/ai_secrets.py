"""Encrypt group model credentials; materialize only for bound workers."""

from __future__ import annotations

import hmac
from copy import deepcopy

from cryptography.fernet import InvalidToken

from .portal_secrets import _fernet

try:
    from ai_providers import api_identity, validate_api_key
except ImportError:
    from ..ai_providers import api_identity, validate_api_key


def _decrypt(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError, ValueError) as exc:
        raise ValueError("已保存的模型密钥无法读取，请重新填写并保存。") from exc


def store_ai_settings(
    value: object, previous: object = None, *, encrypt: bool = True
) -> dict:
    result = deepcopy(value) if isinstance(value, dict) else {}
    old = previous if isinstance(previous, dict) else {}
    key = validate_api_key(result.pop("api_key", ""))
    clear = bool(result.pop("clear_api_key", False))
    endpoint_fields = ("rcon_ip", "rcon_port", "use_https")
    if old and any(result.get(k) != old.get(k) for k in endpoint_fields):
        old = {}
        if result.get("api_key_ciphertext") == (previous or {}).get("api_key_ciphertext"):
            result.pop("api_key_ciphertext", None)
    identity = api_identity(result)
    try:
        same_service = identity == api_identity(old)
    except ValueError:
        same_service = False
    existing = str(result.get("api_key_ciphertext", "") or "")
    if not existing and same_service:
        existing = str(old.get("api_key_ciphertext", "") or "")
    previous_key = str(old.get("api_key", "") or "") if same_service else ""
    # An empty ciphertext is a durable deletion marker. A blank password form
    # keeps its previous ciphertext; an explicit clear must survive projection
    # and cannot resurrect the old key during the final locked snapshot save.
    explicitly_cleared = (
        "api_key_ciphertext" in result and not result["api_key_ciphertext"]
    )
    if clear:
        key = ""
        existing = ""
        previous_key = ""
    elif not key and not explicitly_cleared:
        key = previous_key
    existing_key = ""
    if existing and not clear and not explicitly_cleared:
        try:
            existing_key = _decrypt(existing)
        except ValueError:
            if not key:
                raise
            existing = ""
    if encrypt:
        ciphertext = ""
        if key:
            ciphertext = (
                existing
                if existing and hmac.compare_digest(existing_key, key)
                else _fernet().encrypt(key.encode()).decode("ascii")
            )
        elif not clear and not explicitly_cleared:
            ciphertext = existing
        result["api_key_ciphertext"] = ciphertext
        result["api_key_configured"] = bool(ciphertext)
    else:
        if not key and not clear and existing and not explicitly_cleared:
            key = _decrypt(existing)
        result.pop("api_key_ciphertext", None)
        result["api_key"] = key
        result["api_key_configured"] = bool(key)
    if isinstance(result.get("connections"), list):
        old_connections = {
            item.get("id"): item
            for item in old.get("connections", [])
            if isinstance(item, dict)
        }
        result["connections"] = [
            store_ai_settings(
                item, old_connections.get(item.get("id")), encrypt=encrypt
            )
            for item in result["connections"]
            if isinstance(item, dict)
        ]
    return result


def _stored_cards(stock):
    content = _decrypt(stock["stock_cipher"]) if stock.get("stock_cipher") else stock.get("cards", "")
    return content if isinstance(content, list) else str(content or "").splitlines()


def stock_summary(stock):
    """Expose masked tails only, including inventories stored before stock_count."""
    cards = list(dict.fromkeys(card.strip() for card in _stored_cards(stock) if isinstance(card, str) and card.strip()))
    return {
        "stock_count": len(cards),
        "stock_preview": ["••••" + (card[-4:] if len(card) >= 8 else "") for card in reversed(cards[-20:])],
    }


def store_stock(values, old, *, encrypt=True):
    result = deepcopy(values)
    clear = result.pop("clear_stock", False)
    batch = result.pop("card_input", "")
    if clear and batch.strip():
        raise ValueError("清空和追加卡密请分开操作")
    source = result if "cards" in result or "stock_cipher" in result else old
    cards = [] if clear else list(_stored_cards(source))
    cards.extend(batch.splitlines())
    if any(not isinstance(line, str) for line in cards):
        raise ValueError("已保存的卡密格式无效")
    cards = list(dict.fromkeys(line.strip() for line in cards if line.strip()))
    if any(len(card) > 255 or not card.isprintable() for card in cards):
        raise ValueError("每张卡密最多 255 个可打印字符")
    raw = "\n".join(cards)
    if len(raw.encode()) > 64000:
        raise ValueError("卡池超过 64 KB，请分批使用")
    result.pop("cards", None)
    result.pop("stock_cipher", None)
    if encrypt:
        result["stock_cipher"] = (old.get("stock_cipher") if old.get("stock_cipher")
            and _decrypt(old["stock_cipher"]) == raw else _fernet().encrypt(raw.encode()).decode()) if raw else ""
    else:
        result["cards"] = raw
    result["stock_count"] = len(cards)
    return result


def materialize_ai_secrets(config: dict) -> dict:
    result = deepcopy(config)
    features = result.get("features")
    if isinstance(features, dict) and isinstance(features.get("gift_stock"), dict):
        features["gift_stock"] = store_stock(features["gift_stock"], {}, encrypt=False)
    for feature_key in ("ai_reply", "bunker_calculator", "rcon"):
        ai = features.get(feature_key) if isinstance(features, dict) else None
        if not isinstance(ai, dict):
            continue
        ciphertext = str(ai.pop("api_key_ciphertext", "") or "")
        ai["api_key"] = (
            _decrypt(ciphertext) if ciphertext else str(ai.get("api_key", "") or "")
        )
        ai["api_key_configured"] = bool(ai["api_key"])
        for item in ai.get("connections", []):
            ciphertext = str(item.pop("api_key_ciphertext", "") or "")
            item["api_key"] = (
                _decrypt(ciphertext)
                if ciphertext
                else str(item.get("api_key", "") or "")
            )
            item["api_key_configured"] = bool(item["api_key"])
    return result


def redact_ai_settings(value: object) -> dict:
    result = deepcopy(value) if isinstance(value, dict) else {}
    result["api_key_configured"] = bool(
        result.get("api_key_ciphertext") or result.get("api_key")
    )
    result["api_key"] = ""
    result.pop("api_key_ciphertext", None)
    result.pop("clear_api_key", None)
    if isinstance(result.get("connections"), list):
        result["connections"] = [
            redact_ai_settings(item)
            for item in result["connections"]
            if isinstance(item, dict)
        ]
    return result
