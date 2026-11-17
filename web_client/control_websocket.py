"""Outbound control notifications for Windows portal synchronization.

Windows establishes this authenticated connection to Linux.  The portal never
opens a connection to a Windows machine; it only writes a small revision hint
to an already connected worker after a web configuration save.  The worker
then performs its normal HTTPS exchange to fetch the authoritative payload.
"""

from __future__ import annotations

import asyncio
import hmac
import json
import re
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Iterable, Mapping

from starlette.websockets import WebSocket, WebSocketDisconnect


CONTROL_WS_PROTOCOL = "joker-sync-control-v1"
CONTROL_WS_CLOSE_UNAUTHORIZED = 4401
CONTROL_WS_CLOSE_FORBIDDEN = 4403
CONTROL_WS_CLOSE_BAD_REQUEST = 4400
CONTROL_WS_CLOSE_TIMEOUT = 4408
CONTROL_WS_CLOSE_DUPLICATE = 4429
MAX_CONTROL_MESSAGE_BYTES = 64 * 1024
MAX_CONTROL_CLIENTS = 512

_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")
_GROUP_ID_RE = re.compile(r"^\d{5,20}$")


class PortalControlWebSocketError(RuntimeError):
    """A safe protocol error for the configuration-notification channel."""


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _normalize_client_id(value: object) -> str:
    client_id = str(value or "").strip()
    if not _CLIENT_ID_RE.fullmatch(client_id):
        raise PortalControlWebSocketError("客户端标识格式无效")
    return client_id


def _json_text(message: Mapping[str, object]) -> str:
    try:
        encoded = json.dumps(
            message,
            ensure_ascii=False,
            separators=(",", ":"),
            allow_nan=False,
        )
    except (TypeError, ValueError, OverflowError) as exc:
        raise PortalControlWebSocketError("控制通知格式无效") from exc
    if len(encoded.encode("utf-8")) > MAX_CONTROL_MESSAGE_BYTES:
        raise PortalControlWebSocketError("控制通知过大")
    return encoded


@dataclass
class _ControlConnection:
    websocket: WebSocket
    client_id: str
    connected_at: str = field(default_factory=_now_iso)
    send_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    closed: bool = False


class PortalControlHub:
    """Track Windows workers that can be woken after a portal save."""

    def __init__(self, *, max_clients: int = MAX_CONTROL_CLIENTS) -> None:
        self.max_clients = max(1, int(max_clients))
        self._connections: dict[str, _ControlConnection] = {}
        self._lock = asyncio.Lock()

    async def register(
        self, websocket: WebSocket, client_id: object
    ) -> _ControlConnection:
        normalized_client_id = _normalize_client_id(client_id)
        async with self._lock:
            if (
                len(self._connections) >= self.max_clients
                and normalized_client_id not in self._connections
            ):
                raise PortalControlWebSocketError("Windows 控制通道连接数已达上限")
            previous = self._connections.get(normalized_client_id)
            connection = _ControlConnection(
                websocket=websocket,
                client_id=normalized_client_id,
            )
            self._connections[normalized_client_id] = connection
        if previous is not None:
            previous.closed = True
            try:
                await previous.websocket.close(code=CONTROL_WS_CLOSE_DUPLICATE)
            except Exception:
                pass
        return connection

    async def unregister(self, connection: _ControlConnection) -> None:
        async with self._lock:
            if self._connections.get(connection.client_id) is connection:
                self._connections.pop(connection.client_id, None)
        connection.closed = True

    async def _send(
        self, connection: _ControlConnection, message: Mapping[str, object]
    ) -> None:
        if connection.closed:
            raise PortalControlWebSocketError("Windows 控制通道已断开")
        encoded = _json_text(message)
        async with connection.send_lock:
            send_text = getattr(connection.websocket, "send_text", None)
            if callable(send_text):
                await send_text(encoded)
                return
            send_json = getattr(connection.websocket, "send_json", None)
            if not callable(send_json):
                raise PortalControlWebSocketError("Windows 控制通道不可发送")
            await send_json(json.loads(encoded))

    async def notify_config_changed(
        self,
        client_ids: Iterable[object],
        group_id: object,
        revision: object,
    ) -> int:
        """Notify connected workers that one group has a newer web revision."""

        normalized_group_id = str(group_id or "").strip()
        if not _GROUP_ID_RE.fullmatch(normalized_group_id):
            return 0
        try:
            normalized_revision = max(1, int(revision))
        except (TypeError, ValueError, OverflowError):
            return 0
        targets = {
            str(client_id or "").strip()
            for client_id in client_ids
            if _CLIENT_ID_RE.fullmatch(str(client_id or "").strip())
        }
        if not targets:
            return 0
        async with self._lock:
            connections = [
                self._connections[client_id]
                for client_id in targets
                if client_id in self._connections
            ]
        message = {
            "type": "config_changed",
            "group_id": normalized_group_id,
            "revision": normalized_revision,
            "source": "web",
        }
        delivered = 0
        for connection in connections:
            try:
                await self._send(connection, message)
                delivered += 1
            except Exception:
                await self.unregister(connection)
        return delivered

    async def close(self) -> None:
        async with self._lock:
            connections = tuple(self._connections.values())
            self._connections.clear()
        for connection in connections:
            connection.closed = True
            try:
                await connection.websocket.close(code=1001)
            except Exception:
                pass


def _extract_token(websocket: WebSocket) -> str:
    authorization = str(websocket.headers.get("authorization", "")).strip()
    if not authorization:
        raise PortalControlWebSocketError("缺少同步令牌")
    scheme, _, token = authorization.partition(" ")
    if scheme.lower() != "bearer" or not token.strip():
        raise PortalControlWebSocketError("同步令牌格式无效")
    return token.strip()


def _client_hint(websocket: WebSocket) -> str:
    return str(websocket.headers.get("x-joker-client", "") or "").strip()


async def serve_portal_control_websocket(
    websocket: WebSocket,
    hub: PortalControlHub,
    *,
    expected_token: str,
) -> None:
    """Authenticate one outbound Windows control connection."""

    expected = str(expected_token or "").strip()
    if not expected:
        await websocket.close(code=CONTROL_WS_CLOSE_FORBIDDEN)
        return
    try:
        supplied = _extract_token(websocket)
        if not hmac.compare_digest(supplied, expected):
            raise PortalControlWebSocketError("同步令牌无效")
    except PortalControlWebSocketError:
        await websocket.close(code=CONTROL_WS_CLOSE_UNAUTHORIZED)
        return

    await websocket.accept()
    connection: _ControlConnection | None = None
    try:
        try:
            hello = await asyncio.wait_for(websocket.receive_json(), 10.0)
        except asyncio.TimeoutError:
            await websocket.close(code=CONTROL_WS_CLOSE_TIMEOUT)
            return
        except (WebSocketDisconnect, TypeError, ValueError, json.JSONDecodeError):
            await websocket.close(code=CONTROL_WS_CLOSE_BAD_REQUEST)
            return
        if not isinstance(hello, Mapping):
            await websocket.close(code=CONTROL_WS_CLOSE_BAD_REQUEST)
            return
        if str(hello.get("type", "")).strip().lower() != "hello":
            await websocket.close(code=CONTROL_WS_CLOSE_BAD_REQUEST)
            return
        if str(hello.get("protocol", "")).strip() != CONTROL_WS_PROTOCOL:
            await websocket.close(code=CONTROL_WS_CLOSE_BAD_REQUEST)
            return
        client_id = _normalize_client_id(hello.get("client_id"))
        hinted_client_id = _client_hint(websocket)
        if hinted_client_id and not hmac.compare_digest(
            _normalize_client_id(hinted_client_id), client_id
        ):
            await websocket.close(code=CONTROL_WS_CLOSE_BAD_REQUEST)
            return
        connection = await hub.register(websocket, client_id)
        await hub._send(
            connection,
            {
                "type": "hello_ack",
                "protocol": CONTROL_WS_PROTOCOL,
                "client_id": client_id,
                "server_time": _now_iso(),
            },
        )
        while True:
            try:
                message = await websocket.receive_json()
            except WebSocketDisconnect:
                break
            except (TypeError, ValueError, json.JSONDecodeError):
                await hub._send(connection, {"type": "error", "code": "invalid_json"})
                continue
            if not isinstance(message, Mapping):
                await hub._send(connection, {"type": "error", "code": "invalid_message"})
                continue
            message_type = str(message.get("type", "")).strip().lower()
            if message_type == "ping":
                await hub._send(connection, {"type": "pong", "at": _now_iso()})
            elif message_type == "close":
                break
            else:
                await hub._send(
                    connection,
                    {"type": "error", "code": "unsupported_message"},
                )
    except PortalControlWebSocketError:
        try:
            await websocket.close(code=CONTROL_WS_CLOSE_BAD_REQUEST)
        except Exception:
            pass
    except WebSocketDisconnect:
        pass
    finally:
        if connection is not None:
            await hub.unregister(connection)


__all__ = [
    "CONTROL_WS_CLOSE_FORBIDDEN",
    "CONTROL_WS_PROTOCOL",
    "PortalControlHub",
    "PortalControlWebSocketError",
    "serve_portal_control_websocket",
]
