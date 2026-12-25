from calendar import monthrange
import heapq
import logging
import re
import time
from collections.abc import Mapping
from datetime import date, datetime, timedelta
from itertools import count
from uuid import uuid4

from .group_config import batch_update_group_data, get_group_data, set_group_data, update_group_data


try:
    from ..feature_catalog import SIGNIN_SCHEDULE_KEYS
except ImportError:
    from feature_catalog import SIGNIN_SCHEDULE_KEYS


SIGNIN_HISTORY_LIMIT = 366
logger = logging.getLogger(__name__)
MAX_SIGNIN_RANKING_LIMIT = 100
MAX_SIGNIN_REWARD = 1_000_000
SIGNIN_PROFILE_RECORDS_KEY = "profile_records"
_SIGNIN_PROFILE_ID_RE = re.compile(r"(?:[A-Za-z0-9_-]{1,48}|~rcon(?:-[a-z0-9_-]{1,40})?)")

# Keep the original reward tiers as the fallback for groups that do not opt in
# to a custom reward policy.
DEFAULT_SIGNIN_REWARD_CONFIG = {
    "base_reward": 10,
    "reward_3_days": 30,
    "reward_7_days": 100,
    "reward_14_days": 200,
    "reward_30_days": 500,
}


def _as_int(value, default: int = 0) -> int:
    """Convert legacy numeric values without letting malformed data break stats."""
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return default


def _as_non_negative_int(value, default: int = 0) -> int:
    return max(0, _as_int(value, default))


def _parse_calendar_date(value) -> date | None:
    """Parse the persisted ISO calendar date used by the sign-in store."""
    if isinstance(value, datetime):
        return value.date()
    if isinstance(value, date):
        return value
    if not isinstance(value, str):
        return None
    try:
        return date.fromisoformat(value.strip())
    except ValueError:
        return None


def _current_local_date() -> date:
    """Return today's local calendar date without using a fixed seconds offset."""
    return datetime.now().date()


def _same_signin_period(last_value: object, current: date, mode: object) -> bool:
    """Return whether a prior sign-in belongs to the active period."""
    last = _parse_calendar_date(last_value)
    if last is None:
        return False
    normalized_mode = str(mode or "daily").strip().lower()
    if normalized_mode == "weekly":
        return last.isocalendar()[:2] == current.isocalendar()[:2]
    if normalized_mode == "monthly":
        return (last.year, last.month) == (current.year, current.month)
    return last == current


def _normalize_signin_history(values, last_signin: date | None = None) -> list[str]:
    """Return distinct, chronological ISO dates capped at the history limit."""
    candidates = values if isinstance(values, (list, tuple, set)) else []
    parsed_dates = {
        parsed
        for value in candidates
        if (parsed := _parse_calendar_date(value)) is not None
    }
    if last_signin is not None:
        parsed_dates.add(last_signin)

    recent_dates = sorted(parsed_dates)[-SIGNIN_HISTORY_LIMIT:]
    return [value.isoformat() for value in recent_dates]


def _append_signin_history(record: dict, signin_date: date) -> list[str]:
    """Add one date to a record's bounded sign-in history."""
    return _normalize_signin_history(record.get("signin_history"), signin_date)


def normalize_daily_signin_record(record) -> dict:
    """Return a storage-compatible, safe sign-in record.

    The persisted representation remains a mapping with ISO ``YYYY-MM-DD``
    strings. Unknown keys are retained so old or extended records are not lost.
    """
    normalized = dict(record) if isinstance(record, dict) else {}
    last_signin = _parse_calendar_date(normalized.get("last_signin"))
    normalized["last_signin"] = last_signin.isoformat() if last_signin else ""
    normalized["consecutive_days"] = _as_non_negative_int(
        normalized.get("consecutive_days", 0)
    )
    normalized["total_days"] = _as_non_negative_int(normalized.get("total_days", 0))
    normalized["signin_history"] = _normalize_signin_history(
        normalized.get("signin_history"), last_signin
    )
    normalized.setdefault("user_name", "")
    return normalized


def _record_for_profile(aggregate: dict, profile_id: str = "") -> dict:
    """Select one claim record without treating named profiles as the default."""
    normalized = normalize_daily_signin_record(aggregate)
    profiles = normalized.get(SIGNIN_PROFILE_RECORDS_KEY)
    profiles = profiles if isinstance(profiles, dict) else {}
    if profile_id:
        return normalize_daily_signin_record(profiles.get(profile_id, {}))
    if isinstance(normalized.get("default_record"), dict):
        return normalize_daily_signin_record(normalized["default_record"])
    if not profiles:
        normalized.pop(SIGNIN_PROFILE_RECORDS_KEY, None)
        normalized.pop("default_record", None)
        return normalized

    # Legacy versions only stored the union of all claims. Preserve dates that
    # cannot be attributed to a named profile as the default record.
    named_dates = set()
    for raw_record in profiles.values():
        named_dates.update(normalize_daily_signin_record(raw_record)["signin_history"])
    inferred = dict(normalized)
    inferred["signin_history"] = [
        value for value in normalized["signin_history"] if value not in named_dates
    ]
    inferred["last_signin"] = (
        inferred["signin_history"][-1] if inferred["signin_history"] else ""
    )
    inferred["total_days"] = len(inferred["signin_history"])
    inferred["consecutive_days"] = _recent_streak(inferred["signin_history"])

    inferred.pop(SIGNIN_PROFILE_RECORDS_KEY, None)
    inferred.pop("default_record", None)
    return normalize_daily_signin_record(inferred)


def _rebuild_aggregate(aggregate: dict, profiles: dict, default_record: dict) -> dict:
    """Count calendar days once, retaining totals older than the history window."""
    if not profiles:
        return default_record
    result = dict(aggregate)
    result.pop("claim_details", None)
    dates = set(default_record["signin_history"])
    for record in profiles.values():
        dates.update(normalize_daily_signin_record(record)["signin_history"])
    previous = set(aggregate["signin_history"])
    history = sorted(dates)[-SIGNIN_HISTORY_LIMIT:]
    first = min(previous, default="")
    recent = {day for day in dates if day >= first}
    total = aggregate["total_days"] + len(recent - previous) - len(previous - dates)
    result["total_days"] = max(total, len(history))
    result["signin_history"] = history
    result["last_signin"] = history[-1] if history else ""
    result["consecutive_days"] = _recent_streak(history)
    if history == aggregate["signin_history"]:
        result["consecutive_days"] = aggregate["consecutive_days"]
    elif history and result["consecutive_days"] == SIGNIN_HISTORY_LIMIT:
        result["consecutive_days"] = max(
            SIGNIN_HISTORY_LIMIT, aggregate["consecutive_days"] + len(recent - previous)
        )
    result[SIGNIN_PROFILE_RECORDS_KEY] = profiles
    result["default_record"] = default_record
    return result


def _advance_signin_revision(stats):
    # The next heartbeat can arrive before an older in-flight upload.
    stats["signin_revision"] = max(
        time.time_ns() // 1000, _as_non_negative_int(stats.get("signin_revision")) + 1
    )


def _save_signin_member(group_id, user_id, signin_data, stats, member, user_stats):
    """Commit both rows or reject a concurrent change to the same player."""

    def update_claims(raw):
        current = dict(raw) if isinstance(raw, dict) else {}
        if current.get(user_id) != signin_data.get(user_id):
            raise RuntimeError("sign-in changed during update")
        current[user_id] = member
        return current

    def update_stats(raw):
        current = _normalize_stats_payload(raw)
        if current["users"].get(user_id) != stats["users"].get(user_id):
            raise RuntimeError("member statistics changed during update")
        current["users"][user_id] = user_stats
        _advance_signin_revision(current)
        return current

    batch_update_group_data(
        group_id, [("signin", update_claims), ("stats", update_stats)]
    )


def _claim_details(record: dict, sign_date: str) -> dict:
    details = record.get("claim_details")
    details = details if isinstance(details, dict) else {}
    item = details.get(sign_date)
    item = item if isinstance(item, dict) else {}
    record_id = str(item.get("record_id", "") or "").strip()
    if not re.fullmatch(r"[a-f0-9]{32}", record_id):
        record_id = "legacy-" + sign_date.replace("-", "")
    created_at = _as_non_negative_int(item.get("created_at"))
    if created_at >= 1_000_000_000_000:
        created_at //= 1000
    return {
        "record_id": record_id,
        "reward_order": item.get("reward_order")
        if re.fullmatch(r"joker-[a-f0-9]{32}", str(item.get("reward_order", "")))
        else "",
        "reward_day": _as_non_negative_int(item.get("reward_day")),
        "reward_field": item.get("reward_field", "")
        if item.get("reward_field") in ("amount", "coins", "fragments")
        else "",
        "backend": str(item.get("backend", "legacy") or "legacy")[:16],
        "reward": _as_non_negative_int(item.get("reward", 0)),
        "created_at": created_at if created_at < 32_503_680_000 else 0,
    }


def _recent_streak(values: list[str]) -> int:
    dates = set(values)
    cursor = max((_parse_calendar_date(value) for value in dates), default=None)
    streak = 0
    while cursor and cursor.isoformat() in dates:
        streak += 1
        if cursor == date.min:
            break
        cursor -= timedelta(days=1)
    return streak


def get_daily_signin_status(record, today: date | None = None) -> dict:
    """Calculate a normalized daily sign-in status without reading or writing state."""
    normalized = normalize_daily_signin_record(record)
    current_date = _parse_calendar_date(today) or _current_local_date()
    last_signin = _parse_calendar_date(normalized["last_signin"])
    result = {
        "signed_today": last_signin == current_date,
        "last_signin": normalized["last_signin"],
        "consecutive_days": normalized["consecutive_days"],
        "total_days": normalized["total_days"],
        "user_name": normalized["user_name"],
    }
    return result


def calculate_next_consecutive_days(record, today: date | None = None) -> int:
    """Return the streak earned by signing in on ``today``.

    Calendar dates avoid the old fixed-24-hour subtraction, which is wrong on
    local daylight-saving transitions and less clear at calendar boundaries.
    """
    current_date = _parse_calendar_date(today) or _current_local_date()
    status = get_daily_signin_status(record, current_date)
    if status["signed_today"]:
        return status["consecutive_days"]

    last_signin = _parse_calendar_date(status["last_signin"])
    if last_signin == current_date - timedelta(days=1):
        return max(1, status["consecutive_days"] + 1)
    return 1


def _normalize_stats_payload(stats) -> dict:
    """Keep stats consumers safe while preserving the existing JSON layout."""
    normalized = dict(stats) if isinstance(stats, dict) else {}
    users = normalized.get("users")
    normalized["users"] = dict(users) if isinstance(users, dict) else {}
    return normalized


def _normalize_user_stats(record) -> dict:
    return dict(record) if isinstance(record, dict) else {}

def load_stats(group_id: str) -> dict:
    """加载群组统计"""
    return _normalize_stats_payload(get_group_data(group_id, "stats", {"users": {}}))

def save_stats(group_id: str, stats: dict):
    """保存群组统计"""
    set_group_data(group_id, "stats", stats)

def load_signin_data(group_id: str) -> dict:
    """加载群组签到数据"""
    signin_data = get_group_data(group_id, "signin", {})
    return dict(signin_data) if isinstance(signin_data, dict) else {}

def save_signin_data(group_id: str, data: dict):
    """保存群组签到数据"""
    set_group_data(group_id, "signin", data)


def _signin_plan_name(profile_id, name):
    if name and (
        name != profile_id
        or not re.fullmatch(r"~rcon.*|profile-[0-9a-f]{12}", profile_id)
    ):
        return str(name).strip()[:80]
    if profile_id.startswith("~rcon"):
        return "游戏签到"
    return "历史方案" if profile_id else "默认签到"


def get_recent_signin_records(
    group_id: str,
    *,
    profile_names: Mapping[str, str] | None = None,
    limit: int = 5000,
    user_id: str | None = None,
    group_config: dict | None = None,
) -> list[dict]:
    """Return a bounded newest-first view of successful member sign-ins."""
    try:
        maximum = max(0, min(5000, int(limit)))
    except (TypeError, ValueError, OverflowError):
        maximum = 1000
    if maximum == 0:
        return []

    names = profile_names if isinstance(profile_names, Mapping) else {}
    selected_user = str(user_id or "").strip()
    newest: list[tuple[str, int, int, dict]] = []
    sequence = count()
    data = (
        load_signin_data(group_id)
        if group_config is None
        else group_config.get("signin", {})
    )
    if not isinstance(data, dict):
        return []
    if selected_user:
        data = {selected_user: data.get(selected_user, {})}
    for raw_user_id, raw_aggregate in data.items():
        user_id = str(raw_user_id or "").strip()[:32]
        if not user_id:
            continue
        aggregate = normalize_daily_signin_record(raw_aggregate)
        raw_profiles = aggregate.get(SIGNIN_PROFILE_RECORDS_KEY)
        profile_records = raw_profiles if isinstance(raw_profiles, dict) else {}
        selected_records = list(profile_records.items())
        selected_records.append(("", _record_for_profile(aggregate)))

        for raw_profile_id, raw_record in selected_records:
            profile_id = str(raw_profile_id or "").strip()
            if profile_id and not _SIGNIN_PROFILE_ID_RE.fullmatch(profile_id):
                continue
            record = normalize_daily_signin_record(raw_record)
            profile_name = _signin_plan_name(
                profile_id, names.get(profile_id) or record.get("profile_name")
            )
            user_name = str(aggregate.get("user_name", "") or "").strip()[:80]
            for sign_date in reversed(record["signin_history"]):
                if len(newest) == maximum and sign_date < newest[0][0]:
                    break
                item = {
                    "user_id": user_id,
                    "user_name": user_name,
                    "sign_date": sign_date,
                    "profile_id": profile_id,
                    "profile_name": profile_name,
                    **_claim_details(record, sign_date),
                }
                candidate = (sign_date, item["created_at"], next(sequence), item)
                if len(newest) < maximum:
                    heapq.heappush(newest, candidate)
                elif candidate > newest[0]:
                    heapq.heapreplace(newest, candidate)
    return [entry[-1] for entry in sorted(newest, reverse=True)]


def normalize_signin_reward_config(reward_config: dict | None = None) -> dict:
    """Normalize an optional per-group sign-in reward policy.

    Invalid values deliberately fall back to their established defaults so a
    malformed setting can never deduct points or make sign-in fail. A value of
    zero is valid and can be used to disable a specific reward tier.
    """
    normalized = dict(DEFAULT_SIGNIN_REWARD_CONFIG)
    if not isinstance(reward_config, dict):
        return normalized

    for key, default in DEFAULT_SIGNIN_REWARD_CONFIG.items():
        value = reward_config.get(key, default)
        if isinstance(value, bool):
            continue
        try:
            reward = int(value)
        except (TypeError, ValueError, OverflowError):
            continue
        if 0 <= reward <= MAX_SIGNIN_REWARD:
            normalized[key] = reward
    return normalized


def get_signin_reward(days: int, reward_config: dict | None = None) -> int:
    """获取签到奖励"""
    rewards = normalize_signin_reward_config(reward_config)
    consecutive_days = _as_non_negative_int(days)
    tiers = (
        (30, "reward_30_days"),
        (14, "reward_14_days"),
        (7, "reward_7_days"),
        (3, "reward_3_days"),
    )
    for minimum_days, key in tiers:
        if consecutive_days >= minimum_days:
            return rewards[key]
    return rewards["base_reward"]


def _reward_day(record, today, schedule, streak):
    if schedule == "cycle30":
        return record["total_days"] % 30 + 1
    if schedule == "streak30":
        return (streak - 1) % 30 + 1
    if schedule == "month30":
        boundary = today.replace(day=min(30, monthrange(today.year, today.month)[1]))
        if today < boundary:
            previous = today.replace(day=1) - timedelta(days=1)
            boundary = previous.replace(day=min(30, previous.day))
        start, end = boundary.isoformat(), today.isoformat()
        return 1 + sum(start <= day < end for day in record["signin_history"])
    return streak


def _reward_generation(record, today, schedule):
    resets = record.get("reward_resets")
    if isinstance(resets, dict):
        for day in sorted(resets, reverse=True):
            if _same_signin_period(day, today, schedule):
                return resets[day]
    return ""


def preview_signin_reward(
    group_id: str,
    user_id: str,
    *,
    reward_config: dict | None = None,
    signin_policy: dict | None = None,
) -> dict:
    """Calculate the next claim without changing local or game state.

    Externally applied rewards need the final amount before the transaction is
    sent.  Keeping this preview next to ``signin`` ensures it uses the same
    profile record and daily/weekly/monthly claim window.
    """
    policy = signin_policy if isinstance(signin_policy, dict) else {}
    current_date = _current_local_date()
    profile_id = str(policy.get("profile_id", "") or "").strip()
    if not _SIGNIN_PROFILE_ID_RE.fullmatch(profile_id):
        profile_id = ""
    aggregate = normalize_daily_signin_record(load_signin_data(group_id).get(user_id, {}))

    record = _record_for_profile(aggregate, profile_id)
    schedule_mode = str(policy.get("schedule_mode", "daily") or "daily").strip().lower()
    if schedule_mode not in SIGNIN_SCHEDULE_KEYS:
        schedule_mode = "daily"
    if _same_signin_period(record.get("last_signin"), current_date, schedule_mode):
        period_label = {"weekly": "本周", "monthly": "本月"}.get(schedule_mode, "今天")
        return {
            "success": False,
            "code": "already_signed",
            "message": f"您{period_label}已经签到过了",
            "profile_id": profile_id,
            "sign_date": current_date.isoformat(),
        }
    consecutive_days = calculate_next_consecutive_days(record, current_date)
    reward_day = _reward_day(record, current_date, schedule_mode, consecutive_days)
    return {
        "success": True,
        "code": "preview",
        "reward_day": reward_day,
        "reward": get_signin_reward(reward_day, reward_config),
        "reward_generation": _reward_generation(record, current_date, schedule_mode),
        "consecutive_days": consecutive_days,
        "sign_date": current_date.isoformat(),
        "profile_id": profile_id,
    }


def reset_signin(
    group_id: str,
    user_id: str,
    sign_date: object,
    *,
    signin_policy: dict | None = None,
    record_id: str = "",
    remove_reward: bool = True,
    allow_rcon: bool = True,
    **_unused: object,
) -> dict:
    """Reset exactly one local claim while retaining external reward receipts."""
    date_value = str(sign_date or "").strip()
    parsed_date = _parse_calendar_date(date_value)
    if not parsed_date or parsed_date.isoformat() != date_value:
        return {
            "success": False,
            "code": "invalid_sign_date",
            "message": "签到日期无效。",
        }

    policy = signin_policy if isinstance(signin_policy, dict) else {}
    profile_id = str(policy.get("profile_id", "") or "").strip()
    if profile_id and not _SIGNIN_PROFILE_ID_RE.fullmatch(profile_id):
        return {
            "success": False,
            "code": "invalid_profile",
            "message": "签到方案编号无效。",
        }

    signin_data = load_signin_data(group_id)
    stats = load_stats(group_id)
    aggregate = normalize_daily_signin_record(signin_data.get(user_id, {}))
    raw_profiles = aggregate.get(SIGNIN_PROFILE_RECORDS_KEY)
    profiles = dict(raw_profiles) if isinstance(raw_profiles, dict) else {}
    default_record = _record_for_profile(aggregate)
    if "profile_id" not in policy:
        matches = [
            key
            for key, record in [("", default_record), *profiles.items()]
            if allow_rcon or not str(key).startswith("~rcon")
            if date_value in normalize_daily_signin_record(record)["signin_history"]
        ]
        if len(matches) > 1:
            choices = "、".join(key or "默认" for key in matches)
            return {
                "success": False,
                "code": "ambiguous_profile",
                "message": f"当天有多个签到方案，请在日期后指定方案 ID（{choices}）。",
            }
        if matches:
            profile_id = matches[0]
    selected = _record_for_profile(aggregate, profile_id)
    if date_value not in selected["signin_history"]:
        return {
            "success": False,
            "code": "sign_not_found",
            "message": "未找到该日期的签到记录。",
        }

    details = _claim_details(selected, date_value)
    if not allow_rcon and (profile_id.startswith("~rcon") or details["backend"] == "rcon"):
        return {"success": False, "code": "not_found", "message": "未找到该日期的本地签到记录。"}
    requested_record_id = str(record_id or "").strip()
    if requested_record_id and requested_record_id != details["record_id"]:
        return {
            "success": False,
            "code": "stale_record",
            "message": "该签到记录已更新，请刷新记录列表后重试。",
        }

    # Keep the removed claim identity independently of the visible history.
    # This creates one new payout per authorized reset and survives bot restarts.
    resets = selected.get("reward_resets")
    resets = dict(resets) if isinstance(resets, dict) else {}
    resets[date_value] = details["record_id"]
    selected["reward_resets"] = {day: resets[day] for day in sorted(resets)[-SIGNIN_HISTORY_LIMIT:]}
    previous_latest = selected["last_signin"]
    selected["signin_history"] = [
        value for value in selected["signin_history"] if value != date_value
    ]
    raw_details = selected.get("claim_details")
    raw_details = dict(raw_details) if isinstance(raw_details, dict) else {}
    raw_details.pop(date_value, None)
    selected["claim_details"] = raw_details
    selected["last_signin"] = (
        selected["signin_history"][-1] if selected["signin_history"] else ""
    )
    selected["total_days"] = max(
        0, _as_non_negative_int(selected.get("total_days", 0)) - 1
    )
    streak = _recent_streak(selected["signin_history"])
    if previous_latest == date_value and streak == SIGNIN_HISTORY_LIMIT - 1:
        streak = max(streak, selected["consecutive_days"] - 1)
    selected["consecutive_days"] = streak

    if profile_id:
        profiles[profile_id] = normalize_daily_signin_record(selected)
    else:
        default_record = normalize_daily_signin_record(selected)

    member = _rebuild_aggregate(aggregate, profiles, default_record)
    user_stats = _normalize_user_stats(stats["users"].get(user_id, {}))

    before_points = _as_int(user_stats.get("points", 0))
    user_stats["signin_count"] = max(
        0, _as_non_negative_int(user_stats.get("signin_count", 0)) - 1
    )
    user_stats["total_signins"] = max(
        0, _as_non_negative_int(user_stats.get("total_signins", 0)) - 1
    )
    removed_points = 0
    if remove_reward and details["backend"] == "local" and details["reward"]:
        if before_points < details["reward"]:
            return {
                "success": False,
                "code": "insufficient_points",
                "message": "当前积分不足以撤回原奖励。可勾选「保留积分」或在指令末尾加「仅记录」。",
            }
        removed_points = details["reward"]
        user_stats["points"] = before_points - removed_points
    try:
        _save_signin_member(group_id, user_id, signin_data, stats, member, user_stats)

    except Exception:
        return {
            "success": False,
            "code": "local_write_failed",
            "message": "群签到记录保存失败。",
        }
    return {
        "success": True,
        "code": "reset",
        "sign_date": date_value,
        "profile_id": profile_id,
        "record_id": details["record_id"],
        "profile_name": _signin_plan_name(profile_id, selected.get("profile_name")),
        "reward_order": details["reward_order"],
        "backend": details["backend"],
        "removed_points": removed_points,
        "before_points": before_points,
        "after_points": _as_int(user_stats.get("points", before_points)),
    }


def reset_signin_with_log(
    group_id,
    operator,
    user_id,
    sign_date,
    *,
    profile_id=None,
    record_id="",
    remove_reward=True,
    request_id="",
    allow_rcon=True,
):
    """Run the same audited, single-record operation for chat and web actions."""
    from .audit import add_operation_log

    result = reset_signin(
        group_id,
        user_id,
        sign_date,
        record_id=record_id,
        remove_reward=remove_reward,
        allow_rcon=allow_rcon,
        signin_policy={"profile_id": profile_id} if profile_id is not None else {},
    )
    if request_id and not result["success"]:

        def remember_failure(raw):
            stats = _normalize_stats_payload(raw)
            _advance_signin_revision(stats)
            raw_errors = stats.get("reset_errors")
            errors = dict(raw_errors) if isinstance(raw_errors, dict) else {}
            errors[request_id] = result["message"][:160]
            stats["reset_errors"] = dict(list(errors.items())[-32:])
            return stats

        try:
            update_group_data(group_id, "stats", remember_failure)
        except (OSError, RuntimeError, ValueError, TypeError):
            logger.exception(
                "Unable to save sign-in reset error for group %s", group_id
            )
    plan = result.get("profile_id", profile_id) or "默认"
    if result.get("success"):
        if result["backend"] == "rcon":
            detail = "已发货币保留，下次签到将重新发放奖励"
        elif result["backend"] == "card":
            detail = "历史已发卡密保留"
        elif result["backend"] == "legacy":
            detail = "历史记录缺少奖励明细，保留原奖励"
        elif not remove_reward:
            detail = "仅重置记录，保留原积分"
        else:
            detail = f"已撤回 {result['removed_points']} 积分"
        result["message"] = f"「{result['profile_name']}」已重置，{detail}"
    action = "重置签到" if result["success"] else "重置签到失败"
    if result.get("backend") == "rcon" or str(plan).startswith("~rcon"):
        action = f"RCON {action}"
    reason = f"{sign_date} | {plan} | {result['message']}"
    if result.get("reward_order"):
        reason += f" | 原发奖流水 {result['reward_order']}"
    elif result["success"] and result.get("backend") == "local":
        reason += f" | 积分 {result['before_points']} → {result['after_points']}"
    try:
        add_operation_log(
            group_id,
            operator,
            "",
            action,
            user_id,
            "",
            reason[:200],
            before=result.get("before_points"),
            after=result.get("after_points"),
        )
    except Exception:
        logger.exception(
            "签到日志写入失败 group=%s operator=%s target=%s action=%s reason=%s",
            group_id,
            operator,
            user_id,
            action,
            reason[:200],
        )
    return result


def signin(
    group_id: str,
    user_id: str,
    user_name: str = "",
    reward_config: dict | None = None,
    signin_policy: dict | None = None,
    database_adapter: object | None = None,
    backend: str | None = None,
    reward_field: str = "",
    payout_preview: dict | None = None,
    reward_order: str = "",
) -> dict:
    """签到"""
    signin_data = load_signin_data(group_id)
    stats = load_stats(group_id)

    current_date = date.fromisoformat(payout_preview["sign_date"]) if payout_preview else _current_local_date()
    today = current_date.isoformat()
    now = int(time.time())

    aggregate_user_data = normalize_daily_signin_record(signin_data.get(user_id, {}))
    user_stats = _normalize_user_stats(stats["users"].get(user_id, {}))
    policy = signin_policy if isinstance(signin_policy, dict) else {}
    profile_id = str(policy.get("profile_id", "") or "").strip()
    if not _SIGNIN_PROFILE_ID_RE.fullmatch(profile_id):
        profile_id = ""
    raw_profile_records = aggregate_user_data.get(SIGNIN_PROFILE_RECORDS_KEY)
    profile_records = (
        dict(raw_profile_records) if isinstance(raw_profile_records, dict) else {}
    )
    default_record = _record_for_profile(aggregate_user_data)
    user_data = _record_for_profile(aggregate_user_data, profile_id)
    requested_backend = "rcon" if backend == "rcon" else "local"
    # Sender display-name fields differ between adapters.  Prefer the current
    # event value, then retain an administratively stored name from either
    # persistence store instead of replacing it with an empty string.
    resolved_user_name = (
        str(user_name or "").strip()
        or str(user_data.get("user_name", "") or "").strip()
        or str(aggregate_user_data.get("user_name", "") or "").strip()
        or str(user_stats.get("user_name", "") or "").strip()
    )
    schedule_mode = str(policy.get("schedule_mode", "daily") or "daily").strip().lower()
    if schedule_mode not in SIGNIN_SCHEDULE_KEYS:
        schedule_mode = "daily"
    daily_status = get_daily_signin_status(user_data, current_date)
    period_signed = _same_signin_period(
        user_data.get("last_signin"), current_date, schedule_mode
    )
    later_claim = bool(payout_preview and user_data["last_signin"] > today)
    if later_claim:
        period_signed = any(_same_signin_period(day, current_date, schedule_mode) for day in user_data["signin_history"])
    if period_signed:
        period_label = {"weekly": "本周", "monthly": "本月"}.get(schedule_mode, "今天")
        return {
            "success": False,
            "code": "already_signed",
            "message": f"您{period_label}已经签到过了",
            "consecutive_days": daily_status["consecutive_days"],
            "total_days": daily_status["total_days"],
            "profile_id": profile_id,
        }

    consecutive_days = calculate_next_consecutive_days(user_data, current_date)
    reward_day = _reward_day(user_data, current_date, schedule_mode, consecutive_days)
    reward = get_signin_reward(reward_day, reward_config)
    if payout_preview:
        if (
            payout_preview["profile_id"] != profile_id
            or payout_preview.get("reward_generation", "") != _reward_generation(user_data, current_date, schedule_mode)
        ):
            return {"success": False, "message": "该笔签到已变更，请重新签到。"}
        reward = payout_preview["reward"]
        reward_day = payout_preview["reward_day"]

    database_result = {}
    database_total_days = daily_status["total_days"] + 1
    updated_signin = dict(user_data)
    updated_signin.update(
        {
            "last_signin": today,
            "consecutive_days": consecutive_days,
            "total_days": database_total_days,
            "signin_history": _append_signin_history(user_data, current_date),
            "user_name": resolved_user_name,
        }
    )
    if later_claim:
        # Delivery can finish after a newer period's sign-in, particularly at midnight.
        updated_signin["last_signin"] = user_data["last_signin"]
        updated_signin["consecutive_days"] = max(user_data["consecutive_days"], _recent_streak(updated_signin["signin_history"]))
    if policy.get("profile_name"):
        updated_signin["profile_name"] = str(policy["profile_name"])[:80]
    details = updated_signin.get("claim_details")
    details = dict(details) if isinstance(details, dict) else {}
    details[today] = {
        "record_id": uuid4().hex,
        "reward_day": reward_day,
        "backend": requested_backend,
        "reward": reward,
        "created_at": now,
    }
    if requested_backend == "rcon" and reward_field in ("amount", "coins", "fragments"):
        details[today]["reward_field"] = reward_field
        if re.fullmatch(r"joker-[a-f0-9]{32}", reward_order):
            details[today]["reward_order"] = reward_order
    retained_dates = set(updated_signin["signin_history"])
    updated_signin["claim_details"] = {
        key: value for key, value in details.items() if key in retained_dates
    }
    if profile_id:
        profile_records[profile_id] = updated_signin
    else:
        default_record = updated_signin
    member = _rebuild_aggregate(aggregate_user_data, profile_records, default_record)
    member["user_name"] = resolved_user_name

    updated_stats = dict(user_stats)
    updated_stats.update(
        {
            "points": _as_int(user_stats.get("points", 0))
            + (reward if requested_backend == "local" else 0),
            "signin_count": _as_non_negative_int(user_stats.get("signin_count", 0)) + 1,
            "total_signins": _as_non_negative_int(user_stats.get("total_signins", 0))
            + 1,
            "user_name": resolved_user_name,
            "joined_at": user_stats.get("joined_at", now),
        }
    )
    try:
        _save_signin_member(
            group_id, user_id, signin_data, stats, member, updated_stats
        )

    except Exception:
        return {
            "success": False,
            "code": "local_write_failed",
            "message": "群签到记录保存失败，请稍后重试。",
            "database_result": database_result,
            "reward": reward,
            "profile_id": profile_id,
        }

    result = {
        "success": True,
        "backend": requested_backend,
        "message": f"签到成功！连续签到 {consecutive_days} 天，获得 {reward} 积分",
        "consecutive_days": consecutive_days,
        "total_days": updated_signin["total_days"],
        "points": updated_stats["points"],
        "month_signins": sum(
            day.startswith(today[:7]) for day in updated_signin["signin_history"]
        ),
        "week_signins": sum(
            _same_signin_period(day, current_date, "weekly")
            for day in updated_signin["signin_history"]
        ),
        "reward": reward,
        "profile_id": profile_id,
        "profile_name": str(policy.get("profile_name", "") or "")[:80],
        "reward_day": reward_day,
    }
    return result


def get_signin_status(group_id: str, user_id: str) -> dict:
    """获取签到状态"""
    signin_data = load_signin_data(group_id)
    stats = load_stats(group_id)
    daily_status = get_daily_signin_status(signin_data.get(user_id, {}))
    user_stats = _normalize_user_stats(stats["users"].get(user_id, {}))

    result = {
        "signed_today": daily_status["signed_today"],
        "consecutive_days": daily_status["consecutive_days"],
        "total_days": daily_status["total_days"],
        "points": _as_int(user_stats.get("points", 0)),
        "user_name": daily_status["user_name"] or user_stats.get("user_name", "")
    }
    return result

def get_monthly_signin_summary(
    group_id: str,
    user_id: str,
    today: date | None = None,
) -> dict:
    """Return the requested month's sign-in dates and the user's current status.

    ``today`` is primarily useful to callers rendering a previous/current
    month consistently in tests; invalid values resolve to the local date.
    """
    current_date = _parse_calendar_date(today) or _current_local_date()
    signin_data = load_signin_data(group_id)
    user_data = normalize_daily_signin_record(signin_data.get(user_id, {}))
    history = [
        value
        for value in user_data["signin_history"]
        if (parsed := _parse_calendar_date(value))
        and parsed.year == current_date.year
        and parsed.month == current_date.month
    ]
    status = get_daily_signin_status(user_data, current_date)

    return {
        "month": current_date.strftime("%Y-%m"),
        "signin_days": len(history),
        "dates": history,
        "signed_today": status["signed_today"],
        "consecutive_days": status["consecutive_days"],
        "total_days": status["total_days"],
    }


def _normalize_signin_ranking_limit(limit: int) -> int:
    """Cap ranking output while preserving the default for malformed limits."""
    try:
        normalized = int(limit)
    except (TypeError, ValueError, OverflowError):
        normalized = 10
    return min(MAX_SIGNIN_RANKING_LIMIT, max(0, normalized))


def get_signin_ranking(group_id: str, limit: int = 10) -> list:
    """Return a deterministic ranking by total sign-in days.

    Sign-in data is authoritative. Existing stats are used as a legacy fallback
    for user names and pre-history sign-in totals.
    """
    signin_data = load_signin_data(group_id)
    stats = load_stats(group_id)
    users = stats.get("users", {})
    ranking = []

    for user_id in set(signin_data) | set(users):
        user_signin = normalize_daily_signin_record(signin_data.get(user_id, {}))
        user_stats = _normalize_user_stats(users.get(user_id, {}))
        total_days = user_signin["total_days"]
        if not total_days:
            total_days = _as_non_negative_int(
                user_stats.get("total_signins", user_stats.get("signin_count", 0))
            )
        if not total_days:
            continue

        ranking.append({
            "user_id": user_id,
            "user_name": user_signin["user_name"] or user_stats.get("user_name", ""),
            "total_days": total_days,
            "consecutive_days": user_signin["consecutive_days"],
            "last_signin": user_signin["last_signin"],
        })

    ranking.sort(
        key=lambda item: (
            -item["total_days"],
            -item["consecutive_days"],
            str(item["user_id"]),
        )
    )
    return [
        {"rank": index, **entry}
        for index, entry in enumerate(ranking[:_normalize_signin_ranking_limit(limit)], 1)
    ]


def get_local_signin_summary(
    group_id: str, limit: int = 100, *, group_config: dict | None = None
) -> tuple[dict, list]:
    """Project QQ sign-ins for the portal without modifying the shared claim ledger."""
    if group_config is None:
        users = load_stats(group_id)["users"]
        claims = load_signin_data(group_id)
    else:
        users = _normalize_stats_payload(group_config.get("stats"))["users"]
        claims = group_config.get("signin")
        claims = claims if isinstance(claims, dict) else {}
    today = _current_local_date().isoformat()
    ranking = []
    today_signins = 0
    for user_id in dict.fromkeys((*users, *claims)):
        stats = _normalize_user_stats(users.get(user_id))
        aggregate = normalize_daily_signin_record(claims.get(user_id))
        profiles = aggregate.get(SIGNIN_PROFILE_RECORDS_KEY)
        profiles = profiles if isinstance(profiles, dict) else {}
        local_today = False
        game_count = 0
        for profile_id, raw in [
            ("", _record_for_profile(aggregate)),
            *profiles.items(),
        ]:
            record = normalize_daily_signin_record(raw)
            if str(profile_id).startswith("~rcon"):
                game_count += max(record["total_days"], len(record["signin_history"]))
                continue
            # Older releases could deliver a game reward under a regular profile.
            details = record.get("claim_details")
            details = details if isinstance(details, dict) else {}
            game_dates = {
                day
                for day, claim in details.items()
                if isinstance(claim, dict) and claim.get("backend") == "rcon"
            }
            game_count += len(game_dates)
            local_today |= today in record["signin_history"] and today not in game_dates
        recorded = stats.get(
            "signin_count", stats.get("total_signins", aggregate["total_days"])
        )
        count = max(0, _as_non_negative_int(recorded) - game_count)
        points = _as_int(stats.get("points"))
        has_reset = aggregate.get("reward_resets") or any(
            isinstance(record, dict) and record.get("reward_resets")
            for record in [aggregate.get("default_record"), *profiles.values()]
        )
        if (game_count or has_reset) and not (count or points or local_today):
            continue
        today_signins += int(local_today)
        ranking.append(
            {
                "user_id": user_id,
                "user_name": stats.get("user_name", ""),
                "points": points,
                "signin_count": count,
            }
        )
    ranking.sort(key=lambda item: item["points"], reverse=True)
    total_points = sum(row["points"] for row in ranking)
    group = {
        "total_users": len(ranking),
        "today_signins": today_signins,
        "total_points": total_points,
        "avg_points": int(total_points / len(ranking)) if ranking else 0,
    }
    return group, ranking[:limit]


def get_ranking(group_id: str, limit: int = 10) -> list:
    """获取积分排行"""
    stats = load_stats(group_id)
    users = stats.get("users", {})
    
    ranking = []
    for user_id, data in users.items():
        data = _normalize_user_stats(data)
        ranking.append({
            "user_id": user_id,
            "user_name": data.get("user_name", ""),
            "points": _as_int(data.get("points", 0)),
            "signin_count": _as_non_negative_int(data.get("signin_count", 0)),
            "total_signins": _as_non_negative_int(data.get("total_signins", 0))
        })
    
    ranking.sort(key=lambda x: x["points"], reverse=True)
    return ranking[:limit]

def get_user_info(group_id: str, user_id: str) -> dict:
    """获取用户信息"""
    stats = load_stats(group_id)
    signin_data = load_signin_data(group_id)
    
    user_stats = _normalize_user_stats(stats["users"].get(user_id, {}))
    user_signin = normalize_daily_signin_record(signin_data.get(user_id, {}))
    
    return {
        "user_id": user_id,
        "user_name": user_stats.get("user_name", "") or user_signin.get("user_name", ""),
        "points": _as_int(user_stats.get("points", 0)),
        "signin_count": _as_non_negative_int(user_stats.get("signin_count", 0)),
        "total_signins": _as_non_negative_int(user_stats.get("total_signins", 0)),
        "consecutive_days": user_signin["consecutive_days"],
        "total_signin_days": user_signin["total_days"],
        "last_signin": user_signin["last_signin"],
        "joined_at": user_stats.get("joined_at", 0)
    }

def get_group_stats(group_id: str) -> dict:
    """获取群组统计"""
    stats = load_stats(group_id)
    signin_data = load_signin_data(group_id)
    
    users = stats.get("users", {})
    today_signins = 0
    total_users = len(users)
    total_points = sum(
        _as_int(_normalize_user_stats(user).get("points", 0))
        for user in users.values()
    )

    today = _current_local_date()
    for data in signin_data.values():
        if get_daily_signin_status(data, today)["signed_today"]:
            today_signins += 1
    
    return {
        "total_users": total_users,
        "today_signins": today_signins,
        "total_points": total_points,
        "avg_points": int(total_points / total_users) if total_users > 0 else 0
    }

def add_points(group_id: str, user_id: str, points: int, reason: str = "") -> bool:
    """添加积分"""
    def _update(stats):
        if stats is None:
            stats = {"users": {}}
        if "users"not in stats:
            stats["users"] = {}
        if user_id not in stats["users"]:
            stats["users"][user_id] = {"points": 0}
        stats["users"][user_id]["points"] += points
        return stats
    
    update_group_data(group_id, "stats", _update)
    return True

def deduct_points(group_id: str, user_id: str, points: int, reason: str = "") -> bool:
    """扣除积分"""
    stats = load_stats(group_id)
    user_stats = stats.get("users", {}).get(user_id, {})
    current = user_stats.get("points", 0)
    
    if current < points:
        return False
    
    def _update(stats):
        if stats is None or "users"not in stats:
            return stats
        if user_id in stats["users"]:
            stats["users"][user_id]["points"] -= points
        return stats
    
    update_group_data(group_id, "stats", _update)
    return True

def set_user_name(group_id: str, user_id: str, user_name: str) -> bool:
    """设置并持久化分群成员显示名。

    旧实现只更新已经签到过的成员，导致管理员无法提前初始化名称。
    现在会创建零签到记录，不会增加积分或签到次数。
    """
    normalized_user_id = str(user_id or "").strip()
    normalized_name = str(user_name or "").strip()[:128]
    if not normalized_user_id or not normalized_name:
        return False

    # 更新统计中的用户名，并在需要时初始化用户记录。
    def _update_stats(stats):
        if not isinstance(stats, dict):
            stats = {"users": {}}
        if not isinstance(stats.get("users"), dict):
            stats["users"] = {}
        user = stats["users"].get(normalized_user_id)
        if not isinstance(user, dict):
            user = {}
            stats["users"][normalized_user_id] = user
        user["user_name"] = normalized_name
        user.setdefault("joined_at", int(time.time()))
        return stats
    update_group_data(group_id, "stats", _update_stats)

    # 更新签到中的用户名，并初始化零签到记录。
    def _update_signin(signin):
        if not isinstance(signin, dict):
            signin = {}
        user = signin.get(normalized_user_id)
        if not isinstance(user, dict):
            user = normalize_daily_signin_record({})
            signin[normalized_user_id] = user
        user["user_name"] = normalized_name
        return signin
    update_group_data(group_id, "signin", _update_signin)
    return True


def get_user_name(group_id: str, user_id: str) -> str:
    """读取分群成员的持久化显示名。"""
    normalized_user_id = str(user_id or "").strip()
    if not normalized_user_id:
        return ""
    stats = load_stats(group_id)
    user_stats = _normalize_user_stats(stats.get("users", {}).get(normalized_user_id, {}))
    if user_stats.get("user_name"):
        return str(user_stats["user_name"])
    signin = normalize_daily_signin_record(
        load_signin_data(group_id).get(normalized_user_id, {})
    )
    return str(signin.get("user_name", "") or "")

def clear_stats(group_id: str):
    """清空群组统计"""
    set_group_data(group_id, "stats", {"users": {}})
    set_group_data(group_id, "signin", {})
