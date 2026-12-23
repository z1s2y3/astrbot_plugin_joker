"""Per-group ScumOps HTTP channel."""
import asyncio
import hashlib
import ipaddress
import math
import re
import time
from copy import deepcopy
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
    "兑换礼品卡": "redeem",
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


class RconError(Exception):
    def user_message(self):
        code = str(self)
        messages = {
            "unauthorized": "RCON 认证失败，请管理员检查所选服务器的密钥和端口。",
            "player_not_found": "当前服务器查不到绑定的玩家，请核对 SteamID 和所选服务器。",
            "ambiguous_steam_id": "当前服务器存在重复的 SteamID 记录，请联系管理员。",
            "invalid_steam_id": "绑定的 SteamID 格式无效，请重新核对。",
            "request_not_found": "当前服务器查不到这笔流水，请核对流水号和所选服务器。",
            "value_changed": "余额已变化，请重新查询后再操作。",
            "database_busy": "玩家数据库繁忙，请稍后重试。",
            "database_unavailable": "玩家数据库暂不可用，请联系管理员。",
            "server_not_bound": "游戏服尚未完成授权绑定，请联系管理员。",
            "server_not_ready": "游戏服尚未就绪，请稍后重试。",
            "robot_not_ready": (
                "游戏服主机器人未就绪（robot_not_ready）。"
                "请服主确认配套主机器人已在本服以插件模式启动，并检查授权和心跳。"
            ),
            "game_time_unavailable": "游戏时间暂不可用，请稍后重新查询。",
            "bunkers_unavailable": "地堡数据暂不可用，请稍后重新查询。",
            "stale_data": "服务器返回的数据已过期，请稍后重新查询。",
        }
        if code in messages:
            return messages[code]
        if re.fullmatch("[a-z_]{1,60}", code):
            return f"RCON 请求失败（{code}），请联系管理员。"
        return code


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
        if (body or path == "/requests") and data.get("state") in ("queued", "running", "review"):
            return data
        if response.status_code != 200 or data.get("ok") is not True:
            error = str(data.get("error", ""))
            if (
                body is not None
                and response.status_code == 503
                and data.get("ok") is False
                and error == "robot_not_ready"
                and "requestId" not in data
                and "state" not in data
            ):
                raise _WriteRejected(error)
            raise RconError(error if re.fullmatch("[a-z_]{1,60}", error) else "服务异常")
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

    async def receipt(self, order, steam, data=None):
        for _ in range(5):
            if data is None:
                data = await self.request("/requests", params={"requestId": order})
            if data.get("requestId") != order or str(data.get("steamId")) != steam:
                raise RconError("流水不匹配")
            state = data.get("state")
            if state == "succeeded" and data.get("ok") is True:
                return "已完成"
            if state == "review":
                return "需人工核对，请勿补发"
            if state not in ("queued", "running"):
                raise RconError("未确认")
            await asyncio.sleep(1.5)
            data = None
        return "处理中，请稍后查单"

    async def issue(self, group, steam, action, value, source):
        if not source or not re.fullmatch(r"7656[0-9]{13}", steam):
            return "缺少有效流水或 SteamID"
        token = f"{group}:{steam}:{action}:{source}"
        order = "joker-" + hashlib.sha256(token.encode()).hexdigest()[:32]
        body = {"steamId": steam, "requestId": order}
        if action == "建家":
            path = "/build-permission/grant"
            body["minutes"] = value
        elif action == "兑换":
            return "请登录对应游戏服，使用礼品卡卡密激活。"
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
        try:
            result = await self.request(path, body=body)
            status = await self.receipt(order, steam, result)
        except _WriteRejected as exc:
            return f"{action}未受理 · {exc.user_message()} · 请求号 {order}"
        except RconError as exc:
            if str(exc) == "连接失败或响应异常":
                try:
                    status = await self.receipt(order, steam)
                except RconError:
                    status = "结果未知，请查单，勿重复发放"
            else:
                status = f"请核对（{exc.user_message()}）"
        return f"{action} {status} · 流水 {order}"
