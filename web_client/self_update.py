"""Fast staging helpers for administrator-triggered Linux portal updates.

The web process never executes or fully validates an uploaded archive. It
only applies transport limits, stores private task inputs, and atomically
publishes a request for a root-owned systemd worker. That worker is the
authoritative security boundary: it copies the untrusted ZIP into a root-only
directory, validates its structure, extracts it safely, verifies every
manifest hash, and only then runs the installer.
"""

from __future__ import annotations

import asyncio
import hashlib
import re
import httpx
from urllib.parse import urlsplit
from contextlib import contextmanager
import json
import os
import shutil
import stat
import time
from pathlib import Path
from typing import Any
from uuid import uuid4

from .release_service import format_china_time


LEGACY_UPDATE_ROOT = Path("/www/wwwroot/joker-install")
WWW1_UPDATE_ROOT = Path("/www1/joker-install")


def _default_update_root() -> Path:
    """Prefer the separate /www1 volume so uploads do not fill the root disk."""
    configured = os.getenv("JOKER_WEB_UPDATE_STAGING_DIR", "").strip()
    # An older systemd unit may still export the legacy path.  Treat that
    # value as a fallback once /www1 is available so browser uploads move to
    # the separate data volume without requiring a manual config edit.
    if configured and not (
        configured == str(LEGACY_UPDATE_ROOT)
        and WWW1_UPDATE_ROOT.parent.is_dir()
        and not WWW1_UPDATE_ROOT.parent.is_symlink()
    ):
        return Path(configured)
    if WWW1_UPDATE_ROOT.parent.is_dir() and not WWW1_UPDATE_ROOT.parent.is_symlink():
        return WWW1_UPDATE_ROOT
    return LEGACY_UPDATE_ROOT


UPDATE_ROOT = _default_update_root()
INCOMING_DIR = UPDATE_ROOT / "incoming"
STATUS_FILE = UPDATE_ROOT / "last-status.json"
HISTORY_FILE = UPDATE_ROOT / "update-history.json"
MAX_ARCHIVE_BYTES = 80 * 1024 * 1024
# Multipart boundaries and the small authorization form field add a little
# overhead to the archive. Keep this in sync with the Nginx request limit.
MAX_UPDATE_REQUEST_BYTES = MAX_ARCHIVE_BYTES + 2 * 1024 * 1024
MIN_UPDATE_FREE_BYTES = 768 * 1024 * 1024
PENDING_RELEASE_VERSION = "pending-validation"


class UpdateError(ValueError):
    """A staged portal update cannot be accepted or queued."""


@contextmanager
def _update_admission_lock():
    if os.name != "posix":
        raise UpdateError("网页后台更新仅支持 Linux 服务器部署")
    import fcntl

    lock_path = INCOMING_DIR / ".upload.lock"
    try:
        descriptor = os.open(
            lock_path,
            os.O_RDWR | os.O_CREAT | os.O_CLOEXEC | os.O_NOFOLLOW,
            0o600,
        )
    except OSError as exc:
        raise UpdateError("无法锁定服务器更新队列，请检查目录权限") from exc
    try:
        try:
            fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise UpdateError("已有更新上传正在进行，请等待其完成后再试") from exc
        try:
            yield
        finally:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
    finally:
        os.close(descriptor)


def _ensure_update_capacity() -> None:
    try:
        status_info = STATUS_FILE.lstat()
        if stat.S_ISREG(status_info.st_mode) and status_info.st_size <= 64 * 1024:
            status = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
            if (
                isinstance(status, dict)
                and status.get("state") in {"queued", "installing"}
                and time.time() - status_info.st_mtime < 1800
            ):
                raise UpdateError("已有网页更新任务排队或正在安装，请不要重复上传")
    except FileNotFoundError:
        pass
    except UpdateError:
        raise
    except (OSError, UnicodeDecodeError, ValueError, TypeError):
        raise UpdateError("无法读取更新状态；请先检查服务器更新目录")

    try:
        active_path = INCOMING_DIR / ".active-update"
        if active_path.exists() or active_path.is_symlink():
            active_info = active_path.lstat()
            if (
                not stat.S_ISREG(active_info.st_mode)
                or time.time() - active_info.st_mtime < 1800
            ):
                raise UpdateError("已有更新任务未完成，请勿重复上传")
            task_id = active_path.read_text(encoding="ascii").strip()
            if len(task_id) != 32 or any(
                char not in "0123456789abcdef" for char in task_id
            ):
                raise UpdateError("更新任务记录异常，请检查更新目录")
            discard_staged_update(task_id)
        free_bytes = shutil.disk_usage(UPDATE_ROOT).free
    except UpdateError:
        raise
    except (OSError, UnicodeDecodeError) as exc:
        raise UpdateError("无法读取服务器更新目录或剩余磁盘空间") from exc
    if free_bytes < MIN_UPDATE_FREE_BYTES:
        raise UpdateError("更新目录剩余空间不足，至少需要 768 MB 可用空间")


def get_update_root() -> str:
    """Return the private server directory used for update uploads."""

    return str(UPDATE_ROOT)


def get_update_status() -> dict[str, Any]:
    """Return the root helper's public status without exposing update secrets."""

    try:
        data = json.loads(STATUS_FILE.read_text(encoding="utf-8"))
    except (OSError, ValueError, TypeError):
        data = {"state": "idle", "message": "暂无更新任务"}
    if not isinstance(data, dict):
        return {"state": "unknown", "message": "更新状态文件格式无效"}
    if data.get("state") in {"queued", "installing"}:
        try:
            if time.time() - STATUS_FILE.stat().st_mtime >= 1800:
                data = {
                    "state": "failed",
                    "message": "更新任务已超时，请检查更新日志后重新上传。",
                }
        except OSError:
            pass
    try:
        active = (INCOMING_DIR / ".active-update").lstat()
        if (
            stat.S_ISREG(active.st_mode)
            and time.time() - active.st_mtime < 1800
            and data.get("state") != "installing"
        ):
            data = {
                "state": "queued",
                "message": "更新包正在上传或等待服务器验证，请勿重复提交。",
            }
    except OSError:
        pass
    return {
        "state": str(data.get("state", "unknown"))[:32],
        "message": str(data.get("message", ""))[:300],
        "updated_at": format_china_time(data.get("updated_at", "")),
        "package": str(data.get("package", ""))[:160],
        "release_version": str(data.get("release_version", ""))[:64],
    }


def get_update_history(limit: int = 20) -> list[dict[str, str]]:
    """Read root-worker update results for the administrator release log."""

    try:
        info = HISTORY_FILE.lstat()
        if (
            stat.S_ISLNK(info.st_mode)
            or not stat.S_ISREG(info.st_mode)
            or info.st_size > 256 * 1024
        ):
            return []
        payload = json.loads(HISTORY_FILE.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, ValueError, TypeError):
        return []
    if not isinstance(payload, list):
        return []
    rows: list[dict[str, str]] = []
    for item in payload[: max(1, min(int(limit), 50))]:
        if not isinstance(item, dict):
            continue
        rows.append(
            {
                "state": str(item.get("state", "unknown"))[:32],
                "message": str(item.get("message", ""))[:300],
                "updated_at": format_china_time(item.get("updated_at", "")),
                "package": str(item.get("package", ""))[:160],
                "release_version": str(item.get("release_version", ""))[:64],
                "update_id": str(item.get("update_id", ""))[:32],
            }
        )
    return rows


def _display_filename(upload: Any) -> str:
    """Return a bounded basename safe to show in the administrator audit log."""

    raw_name = str(getattr(upload, "filename", "") or "")
    return raw_name.replace("\\", "/").rsplit("/", 1)[-1].strip()[:160]


class _ReleaseDownload:
    def __init__(self, response, filename):
        self.filename = filename
        self.chunks = response.aiter_bytes(256 * 1024)

    async def read(self, size):
        return await anext(self.chunks, b"")


async def stage_online_update(authorization_code: str, installed_version: str) -> dict[str, Any]:
    """Fetch a stable release from the server-configured HTTPS publisher."""
    base = os.environ.get("JOKER_WEB_RELEASE_BASE_URL", "").strip().rstrip("/") or (
        "https://github.com/z1s2y3/astrbot_plugin_joker/releases/latest/download"
    )
    if urlsplit(base).scheme != "https" or not urlsplit(base).hostname:
        raise UpdateError("在线发布目录必须是 HTTPS 地址")
    if not 24 <= len(authorization_code.strip()) <= 256:
        raise UpdateError("请填写服务器更新授权码")
    async def check_response(response):
        if response.url.scheme != "https":
            raise UpdateError("更新源必须全程使用 HTTPS")
        if response.is_redirect:
            target = response.url.join(response.headers.get("location", ""))
            if target.scheme != "https":
                raise UpdateError("更新源重定向到了不安全的地址")
    try:
        async with httpx.AsyncClient(follow_redirects=True, timeout=30,
                                     event_hooks={"response": [check_response]}) as client:
            async with client.stream("GET", base + "/latest.json") as response:
                response.raise_for_status()
                body = bytearray()
                async for chunk in response.aiter_bytes(8192):
                    body.extend(chunk)
                    if len(body) > 16384:
                        raise UpdateError("在线发布清单过大")
            manifest = json.loads(body)
            version = manifest["release_version"]
            if not isinstance(version, str) or not re.fullmatch(r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}", version):
                raise UpdateError("在线发布版本号无效")
            if re.fullmatch(r"[0-9]+\.[0-9]+\.[0-9]+", installed_version):
                if tuple(map(int, version.split("."))) <= tuple(map(int, installed_version.split("."))):
                    raise UpdateError("当前已是该发布源的最新版本")
            filename = f"Joker_Baota_Remote_v{version}-all-in-one.zip"
            release = manifest["linux_portal"]
            digest = release["sha256"]
            if release["archive"] != filename or not isinstance(digest, str) or not re.fullmatch("[0-9a-f]{64}", digest):
                raise UpdateError("在线发布清单的包名或校验值无效")
            async with client.stream("GET", base + "/" + filename) as response:
                response.raise_for_status()
                return await stage_update_package(_ReleaseDownload(response, filename),
                                                  authorization_code, expected_sha256=digest)
    except httpx.HTTPStatusError as exc:
        raise UpdateError(f"发布源返回 HTTP {exc.response.status_code}，请检查是否已发布 latest.json 和 Linux 包") from exc
    except httpx.HTTPError as exc:
        raise UpdateError("连接更新源失败，请检查服务器网络后重试") from exc
    except (KeyError, TypeError, UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise UpdateError("在线发布清单格式无效") from exc


async def stage_update_package(upload: Any, authorization_code: str, *, expected_sha256: str = "") -> dict[str, Any]:
    """Store bounded task inputs without validating the ZIP in the HTTP path.

    The browser request intentionally avoids opening, decompressing, or
    hashing the archive. Root repeats all trust-sensitive validation after an
    fd-safe handoff, so a malformed ZIP still cannot reach the installer.
    """

    if os.name != "posix":
        raise UpdateError("网页后台更新仅支持 Linux 服务器部署")
    filename = _display_filename(upload)
    if not filename.lower().endswith(".zip"):
        raise UpdateError("只能上传 Joker 网页部署 ZIP 包")
    authorization_code = authorization_code.strip()
    if not 24 <= len(authorization_code) <= 256:
        raise UpdateError("请填写服务器更新授权码")
    if not INCOMING_DIR.is_dir():
        raise UpdateError("服务器尚未启用网页后台更新，请先使用部署包手动升级一次")

    with _update_admission_lock():
        _ensure_update_capacity()
        update_id = uuid4().hex
        active_path = INCOMING_DIR / ".active-update"
        _write_private_text(active_path, update_id + "\n", encoding="ascii")
        temporary = INCOMING_DIR / f".{update_id}.uploading"
        archive_path = INCOMING_DIR / f"{update_id}.zip"
        auth_path = INCOMING_DIR / f"{update_id}.auth"
        staged_path = INCOMING_DIR / f"{update_id}.staged"
        size = 0
        digest = hashlib.sha256() if expected_sha256 else None
        try:
            with temporary.open("xb") as destination:
                os.fchmod(destination.fileno(), 0o600)
                while True:
                    chunk = await upload.read(1024 * 1024)
                    if not chunk:
                        break
                    size += len(chunk)
                    if size > MAX_ARCHIVE_BYTES:
                        raise UpdateError("更新包不能超过 80 MB")
                    if digest is not None:
                        digest.update(chunk)
                    await asyncio.to_thread(destination.write, chunk)
                await asyncio.to_thread(destination.flush)
                await asyncio.to_thread(os.fsync, destination.fileno())
            if size == 0:
                raise UpdateError("上传的更新包为空")

            if digest is not None and digest.hexdigest() != expected_sha256:
                raise UpdateError("在线更新包 SHA-256 校验失败，请重新发布匹配的清单和文件")
            os.replace(temporary, archive_path)
            _write_private_text(auth_path, authorization_code + "\n", encoding="utf-8")
            _write_private_text(staged_path, update_id + "\n", encoding="ascii")
            return {
                "update_id": update_id,
                "filename": filename,
                "size": size,
                "release_version": PENDING_RELEASE_VERSION,
            }
        except asyncio.CancelledError:
            active_path.unlink(missing_ok=True)
            archive_path.unlink(missing_ok=True)
            auth_path.unlink(missing_ok=True)
            staged_path.unlink(missing_ok=True)
            raise
        except UpdateError:
            active_path.unlink(missing_ok=True)
            archive_path.unlink(missing_ok=True)
            auth_path.unlink(missing_ok=True)
            staged_path.unlink(missing_ok=True)
            raise
        except OSError as exc:
            active_path.unlink(missing_ok=True)
            archive_path.unlink(missing_ok=True)
            auth_path.unlink(missing_ok=True)
            staged_path.unlink(missing_ok=True)
            raise UpdateError("无法保存更新包，请检查服务器磁盘和目录权限") from exc
        except Exception:
            active_path.unlink(missing_ok=True)
            archive_path.unlink(missing_ok=True)
            auth_path.unlink(missing_ok=True)
            staged_path.unlink(missing_ok=True)
            raise
        finally:
            temporary.unlink(missing_ok=True)
            close = getattr(upload, "close", None)
            if close is not None:
                result = close()
                if asyncio.iscoroutine(result):
                    await result


def queue_staged_update(update_id: str) -> None:
    """Atomically publish a request watched by the root-owned systemd unit.

    The watcher reacts to ``*.request`` path changes. Writing that final name
    directly lets an eager watcher see a partial task record, so a hidden
    temporary file is flushed first and then atomically renamed into view.
    """

    if len(update_id) != 32 or any(
        character not in "0123456789abcdef" for character in update_id
    ):
        raise UpdateError("更新任务标识无效")
    request_path = INCOMING_DIR / f"{update_id}.request"
    temporary = INCOMING_DIR / f".{update_id}.requesting"
    staged_path = INCOMING_DIR / f"{update_id}.staged"
    try:
        if not staged_path.is_file() or staged_path.is_symlink():
            raise FileNotFoundError("staged update marker missing")
        if request_path.exists() or request_path.is_symlink():
            raise FileExistsError("update request already exists")
        _write_private_text(temporary, update_id + "\n", encoding="ascii")
        os.replace(temporary, request_path)
        staged_path.unlink(missing_ok=True)
    except OSError as exc:
        # Never remove the final filename on failure. It may have been
        # published and moved into the root-only work directory already.
        temporary.unlink(missing_ok=True)
        raise UpdateError("无法排队更新，请使用上传包手动更新") from exc


def discard_staged_update(update_id: str) -> None:
    """Remove an upload when it could not be published to the root worker."""

    if len(update_id) != 32 or any(
        character not in "0123456789abcdef" for character in update_id
    ):
        return
    # Leave ``.request`` untouched: root may have already accepted it. The
    # hidden request temp is safe to remove because the watcher ignores it.
    for filename in (
        f".{update_id}.uploading", f".{update_id}.requesting",
        f"{update_id}.zip", f"{update_id}.auth", f"{update_id}.staged",
    ):
        try:
            (INCOMING_DIR / filename).unlink(missing_ok=True)
        except OSError:
            # The queue failure is more useful than a best-effort cleanup
            # failure, and the root worker rejects incomplete tasks itself.
            pass
    active_path = INCOMING_DIR / ".active-update"
    try:
        if active_path.read_text(encoding="ascii").strip() == update_id:
            active_path.unlink(missing_ok=True)
    except (OSError, UnicodeDecodeError):
        pass


def _write_private_text(path: Path, content: str, *, encoding: str) -> None:
    """Create a private task file without ever following an existing link."""

    descriptor = os.open(
        path,
        os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_CLOEXEC | os.O_NOFOLLOW,
        0o600,
    )
    try:
        with os.fdopen(
            descriptor, "w", encoding=encoding, closefd=False
        ) as destination:
            destination.write(content)
            destination.flush()
            os.fsync(descriptor)
    finally:
        os.close(descriptor)
