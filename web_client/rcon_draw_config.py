"""Validation and encrypted storage for RCON lottery pools."""

from __future__ import annotations

import json
import re
from decimal import Decimal, InvalidOperation
from copy import deepcopy

from cryptography.fernet import InvalidToken

from .portal_secrets import _fernet

POOL_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
AWARD_ID_RE = re.compile(r"^[A-Za-z0-9_-]{1,48}$")
MAX_POOLS = 50
MAX_AWARDS = 50
MAX_CODES = 5000
MAX_CODE_LENGTH = 255


def _integer(value, label, minimum, maximum):
    if isinstance(value, bool):
        raise ValueError(f"{label}必须是整数")
    try:
        number = int(value)
    except (TypeError, ValueError, OverflowError):
        raise ValueError(f"{label}必须是整数") from None
    if number < minimum or number > maximum:
        raise ValueError(f"{label}须为 {minimum} 至 {maximum} 的整数")
    return number


def _probability(value):
    try:
        number = Decimal(str(value).strip())
    except (InvalidOperation, ValueError, AttributeError):
        raise ValueError("奖品概率必须是 0 至 100 的数字") from None
    if not number.is_finite() or number < 0 or number > 100 or number != number.quantize(Decimal("0.01")):
        raise ValueError("奖品概率须为 0 至 100，最多两位小数")
    return int(number * 100)


def _text(value, label, maximum, *, required=False, multiline=False):
    if not isinstance(value, str):
        value = str(value or "")
    value = value.replace("\r\n", "\n").replace("\r", "\n").strip()
    if required and not value:
        raise ValueError(f"{label}不能为空")
    if len(value) > maximum:
        raise ValueError(f"{label}最多 {maximum} 个字符")
    if any(not character.isprintable() and not (multiline and character == "\n") for character in value):
        raise ValueError(f"{label}含有无效字符")
    return value


def normalize_pool(raw, previous=None):
    if not isinstance(raw, dict):
        raise ValueError("奖池资料格式无效")
    previous = previous if isinstance(previous, dict) else {}
    identity = str(raw.get("id", previous.get("id", "")) or "").strip()
    if not POOL_ID_RE.fullmatch(identity):
        raise ValueError("奖池 ID 格式无效")
    name = _text(raw.get("name", previous.get("name", "")), "奖池名称", 60, required=True)
    command = _text(raw.get("command", previous.get("command", "")), "抽奖指令", 256, required=True)
    aliases = [part.strip().lstrip("/／") for part in command.split("|")]
    if len(aliases) > 12 or any(not re.fullmatch(r"[^/／\s|]{1,32}", part) for part in aliases):
        raise ValueError("抽奖指令每个别名须为 1 至 32 个字符，多个别名用 | 分隔")
    folded = [part.casefold() for part in aliases]
    if len(folded) != len(set(folded)):
        raise ValueError("同一奖池的抽奖指令不能重复")
    enabled = raw.get("enabled", previous.get("enabled", True))
    if isinstance(enabled, str):
        enabled = enabled.strip().lower() in {"1", "true", "on", "yes"}
    fee = _integer(raw.get("fee", previous.get("fee", 1)), "每次抽奖费用", 1, 1_000_000_000)
    daily_limit = _integer(raw.get("daily_limit", previous.get("daily_limit", 0)), "每日抽取上限", 0, 100_000)
    return {
        "id": identity,
        "name": name,
        "command": "|".join(aliases),
        "enabled": bool(enabled),
        "fee": fee,
        "daily_limit": daily_limit,
        "awards": deepcopy(previous.get("awards", [])) if isinstance(previous.get("awards", []), list) else [],
    }


def normalize_award(raw, previous=None):
    if not isinstance(raw, dict):
        raise ValueError("奖品资料格式无效")
    previous = previous if isinstance(previous, dict) else {}
    identity = str(raw.get("id", previous.get("id", "")) or "").strip()
    if not AWARD_ID_RE.fullmatch(identity):
        raise ValueError("奖品 ID 格式无效")
    name = _text(raw.get("name", previous.get("name", "")), "奖品名称", 80, required=True)
    kind = str(raw.get("kind", previous.get("kind", "manual")) or "manual").strip()
    if kind not in {"manual", "code"}:
        raise ValueError("请选择卡密奖品或人工发放奖品")
    if "probability_bp" in raw:
        probability = _integer(raw.get("probability_bp"), "奖品概率", 0, 10_000)
    elif "probability" in raw:
        probability = _probability(raw["probability"])
    elif "probability_bp" in previous:
        probability = _integer(previous["probability_bp"], "奖品概率", 0, 10_000)
    else:
        probability = _probability(previous.get("probability", 0))
    win_limit = _integer(raw.get("win_limit", previous.get("win_limit", 0)), "中奖次数上限", 0, 1_000_000)
    description = _text(raw.get("description", previous.get("description", "")), "奖品介绍", 200, multiline=False)
    if "codes" in raw:
        codes = raw["codes"]
    elif "code_input" in raw:
        codes = raw["code_input"].replace("\r", "").split("\n")
    else:
        codes = previous.get("codes", [])
    if isinstance(codes, str):
        codes = codes.replace("\r", "").split("\n")
    if not isinstance(codes, list):
        raise ValueError("卡密格式无效")
    cleaned_codes = []
    seen_codes = set()
    for number, value in enumerate(codes, 1):
        code = str(value or "").strip()
        if not code:
            continue
        if len(code) > MAX_CODE_LENGTH or not code.isprintable():
            raise ValueError(f"第 {number} 行卡密无效，每条最多 {MAX_CODE_LENGTH} 个可打印字符")
        if code in seen_codes:
            raise ValueError("同一奖品的卡密不能重复")
        seen_codes.add(code)
        cleaned_codes.append(code)
    if len(cleaned_codes) > MAX_CODES:
        raise ValueError(f"每个奖品最多设置 {MAX_CODES} 条卡密")
    if kind == "code" and not cleaned_codes:
        raise ValueError("卡密奖品至少需要一条卡密")
    if kind == "manual":
        cleaned_codes = []
    return {
        "id": identity,
        "name": name,
        "kind": kind,
        "probability_bp": probability,
        "win_limit": win_limit,
        "description": description,
        "codes": cleaned_codes,
    }


def validate_modules(raw):
    if isinstance(raw, dict):
        raw = list(raw.values())
    if not isinstance(raw, list) or len(raw) > MAX_POOLS:
        raise ValueError(f"每群最多设置 {MAX_POOLS} 个抽奖奖池")
    result = []
    pool_ids = set()
    pool_names = set()
    commands = set()
    codes = set()
    reserved = {
        "游戏时间", "地堡刷新", "我的余额", "熊币奖惩", "调整熊币", "建家授权", "授权建家",
        "rcon查单", "查询发放", "发放查单", "购买", "补发礼品卡", "兑换礼品卡", "领取抽奖奖品", "奖池",
        "抽奖", "摇奖",
        "查询熊币", "查熊币", "熊币查询", "我的熊币", "熊币", "查询余额", "查余额", "余额查询", "余额",
        "我的金币", "查询金币", "我的碎片", "查询碎片", "签到", "打卡", "每日签到", "绑定SteamID",
        "当前时间", "赞我", "点赞", "点歌", "搜索视频", "骰子", "猜拳", "随机", "抛硬币",
        "今日运势", "幸运数字", "答案之书", "选歌",
    }
    reserved = {value.casefold() for value in reserved}
    for raw_pool in raw:
        if not isinstance(raw_pool, dict):
            raise ValueError("奖池资料格式无效")
        pool = normalize_pool(raw_pool)
        if pool["id"] in pool_ids or pool["name"].casefold() in pool_names:
            raise ValueError("奖池 ID 和名称不能重复")
        pool_ids.add(pool["id"])
        pool_names.add(pool["name"].casefold())
        for alias in pool["command"].split("|"):
            token = alias.casefold()
            if token in commands or token in reserved:
                raise ValueError(f"抽奖指令「{alias}」与其他指令重复")
            commands.add(token)
        awards = raw_pool.get("awards", [])
        if not isinstance(awards, list) or len(awards) > MAX_AWARDS:
            raise ValueError(f"每个奖池最多设置 {MAX_AWARDS} 个奖品")
        clean_awards = []
        ids = set()
        names = set()
        probability = 0
        for raw_award in awards:
            award = normalize_award(raw_award)
            if award["id"] in ids or award["name"].casefold() in names:
                raise ValueError("同一奖池内奖品 ID 和名称不能重复")
            ids.add(award["id"])
            names.add(award["name"].casefold())
            probability += award["probability_bp"]
            if probability > 10_000:
                raise ValueError("单个奖池的奖品概率总和不能超过 100%")
            for code in award["codes"]:
                if code in codes:
                    raise ValueError("不同奖品不能重复使用同一条卡密")
                codes.add(code)
            clean_awards.append(award)
        pool["awards"] = clean_awards
        result.append(pool)
    return result


def draw_modules_for_view(settings):
    settings = settings if isinstance(settings, dict) else {}
    ciphertext = str(settings.get("draw_modules_cipher", "") or "")
    if ciphertext:
        try:
            raw = _fernet().decrypt(ciphertext.encode("ascii")).decode("utf-8")
            return validate_modules(json.loads(raw))
        except (InvalidToken, UnicodeError, ValueError, TypeError, json.JSONDecodeError):
            raise ValueError("已保存的抽奖奖池无法读取，请检查网页加密配置") from None
    return validate_modules(settings.get("draw_modules", []))


def store_draw_modules(settings, previous=None, *, encrypt=True):
    settings = settings if isinstance(settings, dict) else {}
    previous = previous if isinstance(previous, dict) else {}
    modules = (validate_modules(settings["draw_modules"])
               if "draw_modules" in settings else draw_modules_for_view(previous))
    result = {key: deepcopy(value) for key, value in settings.items() if key not in {"draw_modules", "draw_modules_cipher"}}
    if encrypt:
        if modules:
            raw = json.dumps(modules, ensure_ascii=False, separators=(",", ":"))
            old = str(previous.get("draw_modules_cipher", "") or "")
            if old:
                try:
                    same = _fernet().decrypt(old.encode("ascii")).decode("utf-8") == raw
                except (InvalidToken, UnicodeError, ValueError):
                    same = False
            else:
                same = False
            result["draw_modules_cipher"] = old if same else _fernet().encrypt(raw.encode("utf-8")).decode("ascii")
        else:
            result["draw_modules_cipher"] = ""
    else:
        result["draw_modules"] = modules
    return result
