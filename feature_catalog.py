"""Canonical QQ group-management feature catalogue.

This module intentionally has no AstrBot imports so both the bot and the
standalone customer portal can use the same primary-category metadata.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any
import json
from functools import lru_cache
import re


SIGNIN_SUCCESS_TEMPLATE = (
    "签到成功 · {name}\n"
    "本次 +{reward} 积分　·　余额 {balance} 积分\n"
    "连续 {streak} 天　·　本月 {month_count} 天"
)


def signin_success_template(value):
    if not value or value == "{name} 的签到成功，第 {count} 次，奖励 {reward}。":
        return SIGNIN_SUCCESS_TEMPLATE
    return value


# Keep command aliases in the JSON/string projection so old Windows clients
# remain compatible.  The parser accepts the separators commonly entered in
# the Chinese web form, while always returning one canonical list.
COMMAND_ALIAS_SEPARATOR_RE = re.compile(r"[|,，、;；]+")
MAX_COMMAND_ALIASES = 8
MAX_COMMAND_ALIAS_LENGTH = 32


def split_command_aliases(value: object, default: str) -> tuple[str, ...]:
    """Return safe, de-duplicated command tokens in configured order.

    A blank or malformed value falls back to ``default``.  A value such as
    ``"签到|打卡，今日签到"`` therefore becomes three runtime aliases, while
    persistence can continue storing the original compact string.
    """

    fallback = str(default or "").strip().lstrip("/")
    if not fallback or any(ch.isspace() for ch in fallback):
        fallback = "指令"

    raw = str(value or "").strip()
    if not raw:
        raw = fallback
    tokens: list[str] = []
    for item in COMMAND_ALIAS_SEPARATOR_RE.split(raw):
        token = item.strip().lstrip("/")
        if (
            not token
            or len(token) > MAX_COMMAND_ALIAS_LENGTH
            or any(ch.isspace() for ch in token)
            or any(ord(ch) < 0x20 or ord(ch) == 0x7F for ch in token)
        ):
            continue
        if token not in tokens:
            tokens.append(token)
        if len(tokens) >= MAX_COMMAND_ALIASES:
            break
    if not tokens:
        return (fallback,)
    return tuple(tokens)


def primary_command_alias(value: object, default: str) -> str:
    """Return the first alias for help text and backwards-compatible fields."""

    return split_command_aliases(value, default)[0]


def format_command_aliases(value: object, default: str) -> str:
    """Return the canonical separator form used by portal projections."""

    return "|".join(split_command_aliases(value, default))


PERMISSION_LABELS = {
    "member": "所有成员",
    "admin": "群管理员/群主",
    "owner": "群主/机器人主人",
    "owner_whitelist": "机器人主人/白名单群",
    "sub_admin": "分群管理员/群管理员",
}


def permission_label(value: object, default: str = "member") -> str:
    """Return the stable user-facing label for a command permission."""

    key = str(value or default).strip().lower()
    return PERMISSION_LABELS.get(key, PERMISSION_LABELS.get(default, "所有成员"))


@dataclass(frozen=True)
class FeatureCategory:
    key: str
    label: str
    enabled_key: str
    aliases: tuple[str, ...]
    help_handler: str
    summary: str


FEATURE_CATEGORIES: tuple[FeatureCategory, ...] = (
    FeatureCategory("audit", "入群审核", "audit_enabled", ("审核",), "_show_audit_help", "验证、审批、白名单与审核日志"),
    FeatureCategory("blacklist", "黑名单系统", "blacklist_enabled", ("黑名单",), "_show_blacklist_help", "分群/全局黑名单及自动处理"),
    FeatureCategory("mute", "禁言系统", "mute_enabled", ("禁言",), "_show_mute_help", "成员禁言、全体禁言与解禁提示"),
    FeatureCategory("kick", "踢出系统", "kick_enabled", ("踢出",), "_show_kick_help", "踢出、连带踢出与操作记录"),
    FeatureCategory("recall", "撤回系统", "recall_enabled", (), "_show_recall_help", "手动/自动撤回与群消息记录"),
    FeatureCategory("welcome", "入群欢迎", "welcome_enabled", ("欢迎系统", "欢迎"), "_show_welcome_help", "欢迎、退群提示、艾特与延迟"),
    FeatureCategory("reply", "自动回复", "reply_enabled", ("自定义回复",), "_show_reply_help", "精确/模糊回复和触发冷却"),
    FeatureCategory("ai_reply", "AI 回复", "ai_reply_enabled", ("AI回复", "Ollama"), "_show_ai_reply_help", "本群独立配置的多模型回复"),
    FeatureCategory("lottery", "抽奖", "lottery_enabled", ("群抽奖",), "_show_lottery_help", "每群独立奖项、概率、库存与抽取记录"),
    FeatureCategory("stats", "统计系统", "stats_enabled", (), "_show_stats_help", "签到、积分与邀请统计"),
    FeatureCategory("signin", "签到", "stats_enabled", ("每日签到",), "_show_signin_help", "每日签到并领取连续签到积分"),
    FeatureCategory("signin_status", "签到状态", "stats_enabled", ("我的签到",), "_show_signin_status_help", "查看今日、连续及累计签到"),
    FeatureCategory("signin_calendar", "签到日历", "stats_enabled", ("本月签到",), "_show_signin_calendar_help", "查看本月签到日期"),
    FeatureCategory("signin_history", "签到记录", "stats_enabled", ("我的签到记录", "查签到", "查询签到记录"), "_show_signin_help", "按玩家查询签到与奖励记录"),
    FeatureCategory("signin_ranking", "签到排行", "stats_enabled", ("签到排行榜", "连签排行"), "_show_signin_ranking_help", "按累计签到天数排行"),
    FeatureCategory("ranking", "排行榜", "stats_enabled", ("积分排行",), "_show_ranking_help", "查看群积分排行"),
    FeatureCategory("user_info", "我的信息", "stats_enabled", ("个人信息",), "_show_user_info_help", "查看自己的积分和签到资料"),
    FeatureCategory("group_stats", "群统计", "stats_enabled", ("群数据",), "_show_group_stats_help", "查看群签到和积分汇总"),
    FeatureCategory("timed_message", "定时消息", "timed_message_enabled", (), "_show_timed_msg_help", "每日播报及 Cron 定时任务"),
    FeatureCategory("sub_admin", "分群管理员", "sub_admin_enabled", (), "_show_sub_admin_help", "向指定成员授予分群管理权限"),
    FeatureCategory("text_to_image", "文转图", "text_to_image_enabled", (), "_show_text_to_image_help", "机器人文字与图片输出切换"),
    FeatureCategory("group_config", "群设置", "group_config_enabled", ("分群设置",), "_show_group_config_help", "查看和维护本群独立配置"),
    FeatureCategory("keyword_filter", "关键词过滤", "keyword_filter_enabled", ("过滤",), "_show_keyword_filter_help", "关键词/正则过滤及违规动作"),
    FeatureCategory("player_reply", "用户专属回复", "player_reply_enabled", ("专属回复",), "_show_player_reply_help", "为指定成员设置专属随机回复"),
    FeatureCategory("bunker_calculator", "地堡计算器", "bunker_calculator_enabled", ("地堡计算工具",), "_show_bunker_calculator_help", "地堡双列数字与开关计算"),
)


def separate_bunker_settings(features: dict) -> bool:
    """Move the legacy calculator switch without overriding its new settings."""
    scum = features.get("scum")
    if not isinstance(scum, dict) or "bunker_calculator_enabled" not in scum:
        return False
    previous = scum.pop("bunker_calculator_enabled")
    calculator = features.get("bunker_calculator")
    if not isinstance(calculator, dict):
        calculator = {}
        features["bunker_calculator"] = calculator
    if "enabled" not in calculator:
        calculator["enabled"] = (
            previous.strip().lower() not in {"", "0", "false", "off", "no", "否", "关闭"}
            if isinstance(previous, str) else bool(previous)
        )
    return True


_STATS_ACTION_KEYS = {
    "signin",
    "signin_status",
    "signin_calendar",
    "signin_history",
    "signin_ranking",
    "ranking",
    "user_info",
    "group_stats",
}

PRIMARY_CONFIGURABLE_FEATURES: tuple[FeatureCategory, ...] = tuple(
    category for category in FEATURE_CATEGORIES if category.key not in _STATS_ACTION_KEYS
)

# Message history is configured as part of the recall system rather than
# exposed as a 22nd primary menu category, but it must remain available to the
# common feature switch/settings commands.
AUXILIARY_FEATURES: tuple[FeatureCategory, ...] = (
    FeatureCategory(
        "message_cache",
        "群消息记录",
        "message_cache_enabled",
        ("消息记录",),
        "_show_recall_help",
        "保存文本、图片、表情等消息段供撤回和审计",
    ),
    # Lightweight chat games are kept auxiliary so the established primary
    # management menu remains byte-for-byte compatible for older clients.
    FeatureCategory(
        "entertainment",
        "娱乐",
        "entertainment_enabled",
        ("娱乐系统", "小游戏", "娱乐帮助"),
        "_show_entertainment_help",
        "骰子、猜拳和随机选择等轻量互动",
    ),
)
CONFIGURABLE_FEATURES = PRIMARY_CONFIGURABLE_FEATURES + AUXILIARY_FEATURES
FEATURE_BY_KEY = {
    category.key: category
    for category in (*FEATURE_CATEGORIES, *AUXILIARY_FEATURES)
}
FEATURE_BY_COMMAND = {
    command: category
    for category in (*FEATURE_CATEGORIES, *AUXILIARY_FEATURES)
    for command in (category.label, *category.aliases)
}


@lru_cache(maxsize=1)
def feature_alias_map() -> dict[str, str]:
    """Return every accepted key/Chinese name mapped to its enabled key."""
    return {
        name: category.enabled_key
        for category in CONFIGURABLE_FEATURES
        for name in (category.key, category.label, *category.aliases)
    }


RCON_SIGNIN_PROFILE = "~rcon"
SIGNIN_SCHEDULE_CHOICES = (
    ("daily", "每日签到"), ("weekly", "每周一次"), ("monthly", "每月一次"),
    ("streak", "每日连签，断签从头开始"),
    ("cycle30", "每日累计，满 30 天循环"),
    ("month30", "每日累计，每月 30 日重置"),
    ("streak30", "每日连签，断签或满 30 天重来"),
)
SIGNIN_SCHEDULE_KEYS = frozenset(key for key, _ in SIGNIN_SCHEDULE_CHOICES) | {"custom"}


def game_signin_plans(settings):
    """Yield the existing default policy and named policies with stable claim IDs."""
    if not isinstance(settings, dict):
        return
    yield RCON_SIGNIN_PROFILE, settings
    plans = settings.get("signin_plans")
    for plan in plans[:50] if isinstance(plans, list) else ():
        if isinstance(plan, dict) and isinstance(plan.get("id"), str) and re.fullmatch(r"[a-z0-9_-]{1,40}", plan["id"]):
            yield RCON_SIGNIN_PROFILE + "-" + plan["id"], plan


def match_game_signin(settings, token, *, include_disabled=False):
    folded = token.lstrip("/／").casefold()
    if not folded or len(folded) > MAX_COMMAND_ALIAS_LENGTH:
        return None
    for scope, plan in game_signin_plans(settings):
        if not include_disabled and plan.get("rcon_signin") is not True:
            continue
        command = plan.get("rcon_signin_command") or ("游戏签到" if scope == RCON_SIGNIN_PROFILE else "")
        if command and any(folded == alias.casefold() for alias in split_command_aliases(command, "游戏签到")):
            return scope, plan
    return None


def separate_rcon_settings(features):
    """Migrate legacy payout choices without enabling unrelated RCON operations."""
    stats = features.get("stats")
    if not isinstance(stats, dict):
        return
    channel = features.get("rcon")
    channel = dict(channel) if isinstance(channel, dict) else {}
    address = stats.pop("rcon_address", "")
    credentials = {key: stats.pop(key) for key in ("api_key", "api_key_ciphertext", "api_key_configured") if key in stats}
    if address and not channel:
        from urllib.parse import urlsplit

        try:
            address = str(address)
            url = urlsplit(address if "://" in address else "http://" + address)
            channel.update(rcon_ip=url.hostname or "", rcon_port=str(url.port or ""), use_https=url.scheme == "https")
        except ValueError:
            pass
        else:
            channel.update(credentials)
            channel["enabled"] = bool(credentials.get("api_key") or credentials.get("api_key_ciphertext"))
            for key in ("sync_card", "balance", "bunkers", "clock", "build", "adjust"):
                channel[key] = True

    old_toggle = stats.pop("rcon_signin", None)
    old_currency = stats.pop("server_reward", None)
    backend = stats.pop("reward_backend", None)
    # A game policy with its own reward or cycle already belongs to the
    # independent RCON form, even if an older client omitted the currency.
    if "server_reward" not in channel and "rcon_signin" in channel and (
        "schedule_mode" in channel or "signin_base_reward" in channel
    ) and old_currency is None and old_toggle is None:
        channel["server_reward"] = "amount"
    if "server_reward" not in channel and (
        old_currency is not None or old_toggle is not None or backend in ("inherit", "rcon")
        or "rcon_signin" in channel
    ):
        toggle = channel.get("rcon_signin", old_toggle)
        enabled = backend == "rcon" or (backend in (None, "inherit") and toggle in (True, "true", "on", "1"))
        if enabled and old_currency == "card":
            enabled = False
        channel["rcon_signin"] = enabled
        channel["server_reward"] = old_currency if old_currency in ("amount", "coins", "fragments") else "amount"
        if enabled:
            for key in ("schedule_mode", "signin_base_reward", "signin_reward_3_days", "signin_reward_7_days", "signin_reward_14_days", "signin_reward_30_days"):
                if key in stats:
                    channel.setdefault(key, stats[key])
    if channel:
        features["rcon"] = channel


def migrate_rcon_admission(config: dict) -> None:
    """Move the legacy connection override to the group's effective audit policy."""
    features = config.get("features")
    channel = features.get("rcon") if isinstance(features, dict) else None
    if not isinstance(channel, dict) or "admission" not in channel:
        return
    if channel.pop("admission") and channel.get("enabled"):
        audit = features.get("audit")
        if not isinstance(audit, dict):
            audit = features["audit"] = {}
        audit.update(enabled=True, approval_mode="steamid")
        config.update(audit_enabled=True, approval_mode="steamid")


def retire_legacy_gift_cards(features: dict) -> bool:
    """Remove legacy sign-in inventory while retaining the purchased catalog verbatim."""
    changed = False
    stock = features.get("gift_stock")
    if isinstance(stock, dict):
        for key in ("enabled", "cards", "stock_cipher", "stock_count", "stock_preview", "card_input", "clear_stock"):
            if key in stock:
                del stock[key]
                changed = True
        if not stock:
            del features["gift_stock"]
            changed = True
    stats = features.get("stats")
    if isinstance(stats, dict):
        if stats.get("server_reward") == "card":
            separate_rcon_settings(features)
            changed = True
        elif stats.get("reward_backend") == "card":
            del stats["reward_backend"]
            changed = True
    channel = features.get("rcon")
    if isinstance(channel, dict):
        if "redeem" in channel:
            del channel["redeem"]
            changed = True
        if channel.get("server_reward") == "card":
            channel.update(rcon_signin=False, server_reward="amount")
            changed = True
    return changed


def retire_game_gateway(features: dict[str, Any]) -> None:
    """Discard game-server settings before exchanging group configuration."""
    separate_bunker_settings(features)
    separate_rcon_settings(features)
    retire_legacy_gift_cards(features)
    for key in ("scum", "game_commands", "game_servers", "steam_signin"):
        features.pop(key, None)
    group = features.get("group_config")
    if isinstance(group, dict):
        for key in ("database_player_name", "steam_name_as_group_card"):
            group.pop(key, None)
    stats = features.get("stats")
    if isinstance(stats, dict):
        for key in list(stats):
            if key == "bind_command":
                continue
            if key.startswith(("database_", "steam", "bind_", "unbind_", "duplicate_steam", "currency_column")) or key == "signin_mode":
                stats.pop(key)
        if isinstance(stats.get("signin_profiles"), list):
            local_profiles = []
            for item in stats["signin_profiles"]:
                if isinstance(item, str):
                    try:
                        item = json.loads(item)
                    except ValueError:
                        continue
                if isinstance(item, dict) and item.get("mode", item.get("signin_mode", "basic")) == "basic":
                    local_profiles.append({key: value for key, value in item.items()
                                           if not key.startswith(("database_", "steam", "currency_column"))})
            stats["signin_profiles"] = local_profiles


def retire_server_config(config: dict) -> None:
    for key in ("database_player_name", "steam_name_as_group_card", "server_id", "database_path", "sqlite_path"):
        config.pop(key, None)
    features = config.get("features")
    if isinstance(features, dict):
        retire_game_gateway(features)
        migrate_rcon_admission(config)
