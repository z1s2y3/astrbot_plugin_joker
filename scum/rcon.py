"""Per-group ScumOps HTTP channel."""
import asyncio
import hashlib
import ipaddress
import re
from urllib.parse import urlsplit

import httpx


class RconError(Exception):
    pass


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
        self.settings = settings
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
                    headers={"X-API-Key": self.key}, params=params, json=body,
                )
                data = response.json()
            if not isinstance(data, dict):
                raise ValueError
        except (httpx.HTTPError, ValueError):
            raise RconError("连接失败或响应异常") from None
        if (body or path == "/requests") and data.get("state") in ("queued", "running", "review"):
            return data
        if response.status_code != 200 or data.get("ok") is not True:
            error = str(data.get("error", ""))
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
            path = "/gift-card/redeem"
            body["cardValue"] = value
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
        except RconError as exc:
            if str(exc) == "连接失败或响应异常":
                try:
                    status = await self.receipt(order, steam)
                except RconError:
                    status = "结果未知，请查单，勿重复发放"
            else:
                status = f"请核对（{exc}）"
        return f"{action} {status} · 流水 {order}"
