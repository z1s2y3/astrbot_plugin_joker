"""Per-group ScumOps HTTP channel."""
import asyncio
import hashlib
import ipaddress
import math
import re
import time
from copy import deepcopy
from dataclasses import dataclass
from datetime import datetime
from urllib.parse import urlsplit

import httpx

COMMANDS = {
    "游戏时间": "clock",
    "地堡刷新": "bunkers",
    "我的余额": "balance",
    "熊币奖惩": "adjust",
    "调整熊币": "adjust",
    "建家授权": "build",
    "授权建家": "build",
    "rcon查单": "receipt",
    "查询发放": "receipt",
    "发放查单": "receipt",
    "购买": "purchase",
    "补发礼品卡": "gift_redelivery",
    "兑换礼品卡": "redeem",
    "奖池": "draw_list",
    "领取抽奖奖品": "draw_claim",
}
BALANCE_ALIASES = {
    "查询熊币",
    "查熊币",
    "熊币查询",
    "我的熊币",
    "熊币",
    "查询余额",
    "查余额",
    "余额查询",
    "余额",
    "我的金币",
    "查询金币",
    "我的碎片",
    "查询碎片",
}


def match_rcon_command(text: str) -> str | None:
    """Match a complete token before or after AstrBot strips the wake prefix."""
    parts = text.strip().split(maxsplit=1)
    if not parts:
        return None
    token = parts[0].removeprefix("/").removeprefix("／").casefold()
    if token in BALANCE_ALIASES and len(parts) == 1:
        return "balance"
    return COMMANDS.get(token)


def has_rcon_authorization(settings) -> bool:
    """Return whether the portal granted the group a separate RCON entitlement."""
    return isinstance(settings, dict) and settings.get("authorized") is True


class RconError(Exception):
    def user_message(self):
        code = str(self)
        messages = {
            "unauthorized": "RCON 认证失败，请管理员检查所选服务器的密钥和端口。",
            "player_not_found": "当前服务器查不到绑定的玩家，请核对 SteamID 和所选服务器。",
            "ambiguous_steam_id": "当前服务器存在重复的 SteamID 记录，请联系管理员。",
            "invalid_steam_id": "绑定的 SteamID 格式无效，请重新核对。",
            "request_not_found": "当前服务器查不到这次操作，请管理员核对后台记录和所选服务器。",
            "request_id_conflict": "本次操作与已有记录冲突，请管理员核对，勿重复提交。",
            "invalid_minutes": "建家时间应为 1 至 525600 分钟的整数。",
            "online_player_required": "请玩家先进入游戏并保持角色存活，再申请授权。",
            "build_location_required": "未能获取建家位置，请玩家在建家地点保持在线并确保角色存活。",
            "permission_conflict": "玩家已有永久管理权限或权限记录冲突，请联系服主核对。",
            "permission_files_unavailable": "无法读写建家权限文件，请联系服主检查。",
            "value_changed": "余额已变化，请重新查询后再操作。",
            "database_busy": "玩家数据库繁忙，请稍后重试。",
            "database_unavailable": "玩家数据库暂不可用，请联系管理员。",
            "server_not_bound": "游戏服尚未完成授权绑定，请联系管理员。",
            "server_not_ready": "游戏服尚未就绪，请稍后重试。",
            "robot_not_ready": "游戏服机器人尚未就绪，请服主检查是否需要更新，并确认已开启插件模式。",
            "robot_unavailable": "游戏服机器人暂时无法连接，请服主检查运行状态。",
            "robot_binding_mismatch": "游戏服机器人绑定的服务器不匹配，请联系服主核对。",
            "request_expired": "请求已过期，请管理员核对发放记录。",
            "server_session_changed": "游戏服已重新连接，请管理员核对发放记录。",
            "receipt_mismatch": "服务器返回的记录与本次操作不符，请管理员核对。",
            "world_unavailable": "游戏世界尚未加载完成，请稍后重试。",
            "game_time_unavailable": "游戏时间暂不可用，请稍后重新查询。",
            "bunkers_unavailable": "地堡数据暂不可用，请稍后重新查询。",
            "stale_data": "服务器返回的数据已过期，请稍后重新查询。",
        }
        if code in messages:
            return messages[code]
        if code in {
            "robot_update_required", "robot_upgrade_required", "robot_version_too_old",
            "robot_outdated", "robot_version_mismatch",
        }:
            return "游戏服机器人需要更新，请联系服主升级到配套版本。"
        if code in {"busy", "world_busy", "queue_full"}:
            return "服务器繁忙，请稍后再试。"
        if code in {"result_unconfirmed", "receipt_missing", "internal_error"}:
            return "暂时无法确认结果，请管理员核对，勿重复提交。"
        # Only local validation errors carry Chinese text. Remote errors go
        # through _error_code before they reach this boundary.
        if re.search(r"[\u4e00-\u9fff]", code):
            return code
        return "请联系管理员检查服务器状态。"


def _error_code(data):
    code = str(data.get("error") or "").strip().lower()
    return code if re.fullmatch(r"[a-z][a-z0-9_]{0,63}", code) else "unknown_error"


@dataclass(frozen=True)
class RconReceipt:
    order: str
    state: str
    message: str
    error: str = ""

    def log_detail(self):
        identifier = "请求号" if self.state in {"rejected", "unknown"} else "流水号"
        detail = f"{identifier} {self.order} | {self.state}"
        if self.error:
            detail += f" | {self.error}"
        return f"{detail} | {self.message}"


def _build_success(result, minutes):
    permission = result.get("buildPermission") if isinstance(result, dict) else None
    if not isinstance(permission, dict):
        permission = {}
    extended = permission.get("extended") is True
    message = "建家权限续期成功" if extended else "建家授权成功"
    duration = permission.get("minutes")
    if type(duration) is not int or not 1 <= duration <= 525600:
        duration = minutes
    if type(duration) is int and 1 <= duration <= 525600:
        message += f"，{'已延长' if extended else '有效期'} {duration} 分钟"
    try:
        end = datetime.strptime(permission.get("endTime"), "%Y-%m-%d %H:%M:%S")
    except (TypeError, ValueError):
        return message + "。"
    return f"{message}。到期时间为 {end:%Y-%m-%d %H:%M:%S}（服务器时间）。"


class _WriteRejected(RconError):
    """The server rejected the initial write before creating a receipt."""


def _check_freshness(data, headers, path):
    """Reject cached replies and expired live samples, including proxy hits."""
    if (
        data.get("state") in ("cached", "stale")
        or data.get("cached") is True
        or data.get("stale") is True
    ):
        raise RconError("stale_data")
    if path == "/bunkers" and data.get("state", "live") != "live":
        raise RconError("stale_data")
    try:
        age = float(data.get("ageSeconds", 0))
        if int(headers.get("Age", "0")) > 0 or not 0 <= age <= 15:
            raise RconError("stale_data")
        if path in {"/game-time", "/bunkers"} or "sampledAt" in data:
            sample = float(data.get("sampledAt"))
            if not math.isfinite(sample) or abs(time.time() - sample) > 15:
                raise RconError("stale_data")
    except (TypeError, ValueError, OverflowError):
        raise RconError("stale_data") from None


def endpoint(address):
    address = str(address or "").strip()
    try:
        url = urlsplit(address if "://" in address else "http://" + address)
        ip = ipaddress.IPv4Address(url.hostname)
        port = url.port
    except ValueError:
        raise RconError("请填写有效的服务器 IPv4 地址和端口") from None
    if (not ip.is_global or ip.is_multicast or not port or url.scheme not in ("http", "https")
            or url.username is not None or url.query or url.fragment or url.path not in ("", "/")):
        raise RconError("请填写公网 IP:端口")
    return f"{url.scheme}://{ip}:{port}/api/v1"


class Channel:
    def __init__(self, settings, purpose=""):
        self.settings = deepcopy(settings)
        connection = settings
        if "connections" in settings:
            selected = settings.get(f"{purpose}_connection") or settings.get("default_connection")
            rows = settings.get("connections")
            # A missing target must never redirect an operation to another server.
            connection = next((
                row for row in (rows if isinstance(rows, list) else [])
                if isinstance(row, dict) and selected and row.get("id") == selected
            ), {})
        protocol = "https" if connection.get("use_https") else "http"
        ip = connection.get("rcon_ip")
        port = connection.get("rcon_port")
        self.address = f"{protocol}://{ip}:{port}"
        self.key = connection.get("api_key", "")
        self.enabled = bool(settings.get("enabled") and ip and port and self.key)

    def allows(self, feature):
        return self.enabled and self.settings.get(feature) is True

    async def request(self, path, *, params=None, body=None):
        if not self.enabled:
            raise RconError("本群尚未配置 RCON 地址和密钥")
        try:
            async with httpx.AsyncClient(timeout=12, trust_env=False, follow_redirects=False) as client:
                response = await client.request(
                    "POST" if body else "GET", endpoint(self.address) + path,
                    headers={
                        "X-API-Key": self.key,
                        "Cache-Control": "no-cache, no-store, max-age=0",
                        "Pragma": "no-cache",
                    }, params=params, json=body,
                )
                data = response.json()
            if not isinstance(data, dict):
                raise ValueError
        except (httpx.HTTPError, ValueError):
            raise RconError("连接失败或响应异常") from None
        if body is None and (data.get("ok") is True or path == "/requests"):
            _check_freshness(data, response.headers, path)
        if (body or path == "/requests") and data.get("state") in (
            "queued",
            "running",
            "review",
            "failed",
        ):
            return data
        if response.status_code != 200 or data.get("ok") is not True:
            error = _error_code(data)
            if (
                body is not None
                and (400 <= response.status_code < 500 or response.status_code in (200, 503))
                and data.get("ok") is False
                and error not in {"result_unconfirmed", "receipt_missing", "receipt_mismatch", "internal_error"}
                and not data.get("requestId")
                and not data.get("state")
            ):
                raise _WriteRejected(error)
            raise RconError(error)
        return data

    async def player(self, steam, *, writable=None):
        if not re.fullmatch(r"7656[0-9]{13}", str(steam)):
            raise RconError("invalid_steam_id")
        data = await self.request("/player", params={"steamId": steam})
        row = data.get("player")
        if not isinstance(row, dict) or str(row.get("steam_id")) != steam:
            raise RconError("玩家身份不匹配")
        if writable and writable not in (data.get("editableFields") or []):
            raise RconError("服务器未开放该奖励字段")
        return row

    async def balance(self, steam):
        row = await self.player(steam)
        name = str(row.get("user_name") or row.get("nick_name") or "我的余额")
        name = " ".join(name.split()).replace(steam, "****" + steam[-4:])[:60]
        lines = []
        for field, label in (
            ("amount", "熊币"),
            ("coins", "金币"),
            ("fragments", "碎片"),
        ):
            value = str(row.get(field, "")).strip()
            lines.append(
                f"{label} {value if re.fullmatch(r'-?[0-9]{1,19}', value) else '暂不可用'}"
            )
        return f"{name} · {time.strftime('%H:%M:%S')} 查询\n" + " · ".join(lines)

    async def world(self, command):
        if command == "/游戏时间":
            data = await self.request("/game-time")
            return f"游戏时间 {data['timeText']} · {data['timeMultiplier']} 倍速"
        data = await self.request("/bunkers")
        lines = []
        for item in data["items"]:
            active = item["isActive"]
            when = item.get("closesAt" if active else "nextActivationAt")
            state = "已开放" if active else "关闭中"
            if when is not None:
                seconds = max(0, int(when - data["sampledAt"]))
                state += f" · {seconds // 60}分{seconds % 60}秒后" + ("关闭" if active else "开放")
            lines.append(f"{item.get('sector') or '未知区格'} {state}")
        return "\n".join(lines) or "暂无地堡记录"

    async def receipt(self, order, steam, data=None, *, action="", minutes=None, expected_fields=None):
        label = action or "发放"
        for attempt in range(5):
            if data is None:
                data = await self.request("/requests", params={"requestId": order})
            if data.get("requestId") != order or str(data.get("steamId")) != steam:
                raise RconError("receipt_mismatch")
            result = data.get("result")
            if not action and (
                data.get("action") in ("build", "build-permission/grant")
                or (not data.get("action") and isinstance(result, dict) and "buildPermission" in result)
            ):
                label = "建家授权"
            state = data.get("state")
            if state == "succeeded" and data.get("ok") is True:
                if expected_fields is not None:
                    fields = result.get("fields") if isinstance(result, dict) else None
                    if not isinstance(fields, dict) or any(
                        str(fields.get(key)) != str(value) for key, value in expected_fields.items()
                    ):
                        raise RconError("receipt_mismatch")
                if label == "建家授权":
                    message = _build_success(result, minutes)
                else:
                    message = f"{label}成功。"
                return RconReceipt(order, state, message)
            if state == "review":
                return RconReceipt(
                    order, state, f"{label}结果需管理员核对，请勿重复提交。", _error_code(data)
                )
            if state == "failed":
                error = _error_code(data)
                detail = RconError(error).user_message()
                return RconReceipt(order, state, f"{label}失败。{detail}", error)
            if state not in ("queued", "running"):
                raise RconError("result_unconfirmed")
            if attempt < 4:
                await asyncio.sleep(1.5)
            data = None
        return RconReceipt(order, state, f"{label}正在处理中，请稍后由管理员查询结果，勿重复提交。")

    async def issue(self, group, steam, action, value, source):
        if not source or source == "0":
            return "无法识别本条消息，请重新发送指令。"
        if not re.fullmatch(r"7656[0-9]{13}", str(steam)):
            return RconError("invalid_steam_id").user_message()
        steam = str(steam)
        token = f"{group}:{steam}:{action}:{source}"
        order = "joker-" + hashlib.sha256(token.encode()).hexdigest()[:32]
        body = {"steamId": steam, "requestId": order}
        if action == "建家":
            if type(value) is not int or not 1 <= value <= 525600:
                return RconError("invalid_minutes").user_message()
            path = "/build-permission/grant"
            body["minutes"] = value
        elif action == "兑换":
            return "请按购买后机器人私聊发送的使用说明操作。"
        else:
            row = await self.player(steam)
            previous = str(row.get("amount"))
            if not re.fullmatch(r"-?[0-9]+", previous):
                raise RconError("熊币余额无效")
            balance = int(previous) + value
            if balance < 0:
                return "熊币余额不足"
            path = "/player/update"
            body.update(fields={"amount": balance}, expected={"amount": previous})
        label = "建家授权" if action == "建家" else "熊币调整"
        write_error = ""
        try:
            result = await self.request(path, body=body)
        except _WriteRejected as exc:
            return RconReceipt(order, "rejected", f"{label}失败。{exc.user_message()}", str(exc))
        except RconError as exc:
            # A lost response may hide a successful write. Only read the
            # original order from here, never send another grant.
            write_error = str(exc)
            result = None
        try:
            return await self.receipt(order, steam, result, action=label, minutes=body.get("minutes"))
        except RconError as exc:
            error = f"{write_error} | {exc}" if write_error else str(exc)
            return RconReceipt(
                order, "unknown", f"{label}结果暂时无法确认，请管理员核对，勿重复提交。", error
            )
