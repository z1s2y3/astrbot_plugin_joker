"""FastAPI application for the Joker customer configuration portal."""

from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import hmac
import json
import logging
import re
from contextlib import asynccontextmanager
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from time import perf_counter, sleep
from time import time as unix_time
from types import SimpleNamespace
from typing import Annotated, Any
from urllib.parse import quote, urlencode, urlsplit
from uuid import uuid4
from weakref import WeakValueDictionary

from fastapi import BackgroundTasks, Depends, FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse, Response
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates
from sqlalchemy import delete, func, or_, select
from sqlalchemy.exc import IntegrityError, SQLAlchemyError
from sqlalchemy.orm import Session
from starlette.concurrency import run_in_threadpool

from . import remote_store, reply_asset_service, theme_service
from .ai_secrets import redact_ai_settings
from .console_service import (
    DEFAULT_CONSOLE_KEYWORDS,
    get_console_settings,
    normalize_console_keywords,
    save_console_settings,
    user_can_view_console,
)
from .cookie_service import (
    format_session_max_age,
    get_session_max_age,
    save_session_max_age,
)
from .database import get_db, get_session_factory, init_database
from .database_archive import (
    ensure_existing_archived,
    list_database_archives,
    read_database_archive,
)
from .email_service import (
    VerificationCodeError,
    consume_password_reset_code,
    consume_registration_code,
    get_email_config_view,
    get_feedback_recipient,
    request_password_reset_code,
    request_registration_code,
    save_email_config,
    send_feedback_notification,
    send_test_email,
)
from .execution_control import (
    execution_control_for_client,
    get_execution_client_last_seen,
    get_execution_client_liveness_map,
    get_execution_control,
    list_execution_clients,
    record_execution_client,
    save_execution_control,
)
from .feature_schema import (
    FEATURE_BY_KEY,
    RCON_ENDPOINT_FIELDS,
    RCON_SIGNIN_FIELDS,
    SIGNIN_SCHEDULE_CHOICES,
    RCON_ROUTES,
    STEAM_BINDING_FIELDS,
    display_value,
    parse_field_value,
)
from .rcon_settings import parse_rcon_form, rcon_probe
from .group_navigation import FEATURE_LABELS, group_navigation
from .global_config import (
    GENERAL_FIELDS,
    get_general_values,
    get_global_feature_values,
    load_global_config,
    sync_global_to_groups,
    update_general_values,
    update_global_feature_values,
)
from .integration_service import (
    browse_ftp_directory,
    delete_ftp_connection,
    delete_integration_profile,
    fetch_validated_ftp_database,
    find_default_ftp_database,
    get_active_integration_profile,
    get_ftp_connection_view,
    get_integration_config_view,
    get_saved_ftp_connection_config,
    get_windows_database_profile_projection,
    list_ftp_connections,
    list_integration_profiles,
    migrate_legacy_group_ftp_connections,
    mutate_ftp_database_signin,
    normalize_integration_profile_id,
    rename_ftp_database_member,
    rename_integration_profile,
    reset_ftp_database_signin,
    save_database_snapshot,
    save_ftp_connection,
    save_ftp_database_selection,
    save_server_database_binding,
    set_active_integration_profile,
    set_integration_profile_enabled,
    test_integration_connection,
    upload_validated_ftp_database,
    validate_ftp_database_file,
    validate_ftp_database_steam_id,
)
from .models import (
    AuditLog,
    GameAuthorization,
    GroupAccess,
    GroupConfigSnapshot,
    LoginAttempt,
    PortalDatabaseArchive,
    PortalDatabaseSnapshot,
    PortalFeedback,
    User,
    utcnow,
)
from .music_source_settings import (
    MUSIC_CARD_DEFAULT_SIGN_URL,
    get_music_source_services,
    save_music_source_services,
    test_music_card_signer,
    test_soda_music_source,
)
from .pagination import DEFAULT_PAGE_SIZE, pagination_metadata, parse_page
from .release_service import get_installed_release_info
from .runner_interface import get_runner_deployment, set_linux_migration_prepared
from .site_data import account_data_counts
from .security import (
    card_pepper_proof,
    ensure_csrf_token,
    game_card_fingerprint,
    hash_password,
    normalize_game_card,
    normalize_username,
    valid_csrf,
    validate_email,
    validate_group_id,
    validate_password,
    validate_root_relative_redirect,
    validate_username,
    verify_password,
)
from .self_update import (
    MAX_UPDATE_REQUEST_BYTES,
    UpdateError,
    discard_staged_update,
    get_update_history,
    get_update_root,
    get_update_status,
    queue_staged_update,
    stage_update_package,
    stage_online_update,
)
from .services import (
    PortalError,
    _format_runtime_timestamp,
    _normalize_runtime_panels,
    _safe_sync_state,
    add_audit_log,
    add_auto_reply,
    add_group_sub_admin,
    add_timed_task,
    add_user_reply,
    apply_rcon_authorization,
    apply_feature_values,
    apply_lottery_award_action,
    apply_lottery_campaign_action,
    apply_rcon_draw_award_action,
    apply_rcon_draw_pool_action,
    apply_signin_profile_action,
    apply_game_signin_plan,
    authorization_state,
    can_remove_admin,
    claim_activated_card,
    clone_group_config,
    delete_auto_reply,
    delete_timed_task,
    delete_unused_license_key,
    delete_user_reply,
    generate_admin_license_keys,
    get_admin_license_overview,
    get_feature_values,
    get_group_member_directory,
    get_group_view,
    get_user_group,
    group_config_module,
    known_group_ids,
    list_admin_groups,
    list_user_groups,
    remote_data_mode,
    set_power,
    toggle_timed_task,
    update_timed_task,
    upsert_snapshot,
    has_group_rcon_access,
    user_has_login_entitlement,
)
from .session_middleware import PortalSessionMiddleware
from .settings import Settings
from .update_log import get_update_log

BASE_DIR = Path(__file__).resolve().parent
logger = logging.getLogger(__name__)
SLOW_REQUEST_LOG_MS = 1500
SYNC_STATUS_PUBLIC_FIELDS = (
    "online", "pending", "status", "connection_state", "badge", "text", "display_text",
    "detail", "revision", "applied_revision", "last_seen_text", "saved_at", "saved_by",
    "refresh_requested", "refresh_stalled", "refresh_age_seconds", "online_client_count",
    "online_pending_count", "offline_pending_count", "all_applied_revision",
)

# A Windows heartbeat and a browser save can legitimately touch the same
# snapshot row at the same time. Retry only database errors known to be
# transient; permanent schema/serialization errors remain visible in the
# portal log instead of being hidden behind an endless retry loop.
_SYNC_DB_RETRY_MARKERS = (
    "database is locked",
    "lock wait timeout",
    "deadlock",
    "try restarting transaction",
    "error 1205",
    "error 1213",
    "1205",
    "1213",
)


def _is_retryable_sync_storage_error(exc: BaseException) -> bool:
    current: BaseException | None = exc
    seen: set[int] = set()
    while isinstance(current, BaseException) and id(current) not in seen:
        seen.add(id(current))
        text = str(current).lower()
        if any(marker in text for marker in _SYNC_DB_RETRY_MARKERS):
            return True
        current = getattr(current, "__cause__", None) or getattr(
            current, "__context__", None
        )
    return False


def _sync_storage_failure_code(prefix: str, exc: BaseException | None) -> str:
    """Return a short safe storage category for the Windows terminal."""

    raw = type(exc).__name__ if isinstance(exc, BaseException) else "unknown"
    suffix = re.sub(r"[^a-z0-9]+", "_", raw.lower()).strip("_") or "unknown"
    return f"{prefix}_{suffix}"[:63]


def _public_request_origin(request: Request) -> str:
    """Return the public origin when the portal is behind a trusted proxy."""
    fallback = str(request.base_url).rstrip("/")
    forwarded_scheme = str(request.headers.get("x-forwarded-proto", "") or "")
    forwarded_host = str(request.headers.get("x-forwarded-host", "") or "")
    scheme = forwarded_scheme.split(",", 1)[0].strip().lower()
    host = forwarded_host.split(",", 1)[0].strip()
    if scheme in {"http", "https"} and host and not any(
        char.isspace() or char in "/\\@?#" for char in host
    ):
        parsed = urlsplit(f"{scheme}://{host}")
        if (
            parsed.netloc == host
            and not parsed.path
            and not parsed.query
            and not parsed.fragment
        ):
            return f"{scheme}://{host}"
    # The official Linux installer writes this from its validated domain. It
    # is only a fallback for CDN/proxy configurations that drop forwarded
    # headers, so the customer-facing page never needs an address input.
    try:
        configured = str(
            getattr(getattr(request.app.state, "settings", None), "public_origin", "")
            or ""
        ).strip().rstrip("/")
    except Exception:
        configured = ""
    return configured or fallback


def _update_status_with_installed_release() -> dict:
    """Combine root-worker progress with the code version serving this request."""

    status = dict(get_update_status())
    status["installed_release"] = get_installed_release_info()
    return status




def _run_saved_ftp_browse(
    path: str | None,
    owner_id: int,
    portal_settings: Settings,
    group_id: str | None = None,
    profile_id: str | None = None,
):
    """Browse FTP in a worker using a thread-local portal session."""

    session = get_session_factory()()
    try:
        config = get_saved_ftp_connection_config(
            session,
            portal_settings,
            owner_id,
            group_id=group_id,
            profile_id=profile_id,
        )
        return browse_ftp_directory(
            config, path, group_id=group_id, profile_id=profile_id
        )
    except SQLAlchemyError as exc:
        raise PortalError("网页数据库暂时不可用，请稍后重试") from exc
    finally:
        session.close()











# Keep administrator and customer sessions in separate browser cookies.  The
# signed payload format and expiry policy remain shared, but logging into one
# portal area can no longer overwrite or authenticate the other area.
ADMIN_SESSION_COOKIE = "joker_admin_session"
USER_SESSION_COOKIE = "joker_user_session"
LEGACY_SESSION_COOKIE = "joker_portal_session"


def _session_cookie_for_scope(scope) -> str:
    """Select the session namespace from the route (and safe referrer hints)."""

    path = str(scope.get("path", ""))
    if path == "/admin" or path.startswith("/admin/"):
        return ADMIN_SESSION_COOKIE
    if path == "/user" or path.startswith("/user/"):
        return USER_SESSION_COOKIE

    # Asset URLs are shared by both templates and the root compatibility page
    # has no role prefix.  A same-origin referrer preserves the active area;
    # otherwise inspect only cookie names, never a host supplied by the user.
    headers = {
        bytes(key).lower(): bytes(value)
        for key, value in scope.get("headers", [])
    }
    referer = headers.get(b"referer", b"").decode("latin-1", "ignore")
    referrer_path = urlsplit(referer).path
    if referrer_path == "/admin" or referrer_path.startswith("/admin/"):
        return ADMIN_SESSION_COOKIE
    if referrer_path == "/user" or referrer_path.startswith("/user/"):
        return USER_SESSION_COOKIE

    cookie_header = headers.get(b"cookie", b"").decode("latin-1", "ignore")
    names = {
        item.split("=", 1)[0].strip()
        for item in cookie_header.split(";")
        if "=" in item
    }
    if ADMIN_SESSION_COOKIE in names and USER_SESSION_COOKIE not in names:
        return ADMIN_SESSION_COOKIE
    return USER_SESSION_COOKIE


def _process_sync_exchange(
    client_id: str,
    groups: list,
    known_group_ids: list,
    console_events: list,
    apply_failures: list,
    authoritative_group_ids: bool,
    runtime_summaries: dict | None = None,
    config_source_complete: bool | None = None,
    auth_source_complete: bool | None = None,
    sync_scope_complete: bool = False,
    portal_settings: Settings | None = None,
    game_auth_source_complete: bool | None = None,
    public_origin: str = "",
    local_group_ids: list | None = None,
) -> dict:
    """Run one Windows exchange away from Uvicorn's event loop.

    SQLAlchemy's regular Session and the remote-store row locks are
    synchronous.  Keeping the complete transaction in one worker thread
    prevents a slow MySQL lock or a large group projection from delaying
    unrelated customer form requests while preserving transaction ordering.
    """

    # The request dependency session belongs to Uvicorn's event-loop thread.
    # Never pass it to this worker: SQLAlchemy sessions are intentionally not
    # thread-safe and a slow sync can otherwise corrupt a concurrent request.
    # New Windows clients report the health of the group-config and auth
    # sources independently.  A readable config source can safely fulfill a
    # group pull while auth.json is recovering, provided the server keeps the
    # previous card fields unchanged.  The HTTP boundary supplies a safe
    # compatibility inference for older clients that omit these fields.
    if config_source_complete is None:
        config_source_complete = bool(authoritative_group_ids)
    if auth_source_complete is None:
        auth_source_complete = bool(authoritative_group_ids)
    config_source_complete = bool(config_source_complete)
    auth_source_complete = bool(auth_source_complete)
    game_auth_source_complete = bool(game_auth_source_complete)
    # A missing/corrupt config source cannot fulfill a web configuration
    # request.  Keep that exchange heartbeat-only.  An auth-only degradation
    # is handled by ``remote_store.apply_bot_exchange`` as a config-only
    # projection that preserves existing authorization/card values.
    protected_heartbeat = not config_source_complete
    if protected_heartbeat:
        # Preserve only the independent game heartbeat.  QQ configuration and
        # runtime data remain blocked while the local config source is unreadable.
        groups = [
            item
            for item in groups
            if isinstance(item, dict) and isinstance(item.get("game_auth"), dict)
        ]
        known_group_ids = []
        # Console events are group-scoped runtime data.  Do not accept or
        # acknowledge them while the Windows side cannot prove that its local
        # configuration/auth sources were read completely.
        console_events = []
        runtime_summaries = {}
        apply_failures = []
        local_group_ids = []

    db = get_session_factory()()
    try:
        record_execution_client(db, client_id)
        execution_control = execution_control_for_client(db, client_id)
        if not execution_control["client_allowed"]:
            # Keep the response successful so older Windows clients do not
            # enter an HTTP retry loop. New clients persist this decision and
            # stop processing local plugin events immediately.
            db.commit()
            return {
                "status": "ok",
                "blocked": True,
                "client_id": client_id,
                "execution_control": execution_control,
                "changes": [],
                "console_events": [],
                "accepted_console_event_ids": [],
                "reported_failures": [],
                "missing_group_ids": [],
                "refresh_group_ids": [],
                "bound_group_ids": [],
                "managed_group_ids": [],
                "runtime_accepted_group_ids": [],
                "message_cache_replay_requests": [],
                "claimable_group_ids": [],
                "console": {"enabled": False, "messages_enabled": False},
                "config_source_complete": config_source_complete,
                "auth_source_complete": auth_source_complete,
                "game_auth_source_complete": game_auth_source_complete,
                "sync_scope_complete": bool(sync_scope_complete),
            }
        # Commit the bounded runtime batch with the exchange before acknowledging
        # it. A later heartbeat may already contain a replacement or an unbind.
        stored_runtime_groups: set[str] = set()
        changes = remote_store.apply_bot_exchange(
            db,
            client_id,
            groups,
            known_group_ids,
            authoritative_group_ids=authoritative_group_ids,
            runtime_summaries=runtime_summaries,
            stored_runtime_groups=stored_runtime_groups,
            config_source_complete=config_source_complete,
            auth_source_complete=auth_source_complete,
            sync_scope_complete=sync_scope_complete,
            game_auth_source_complete=game_auth_source_complete,
            local_group_ids=local_group_ids,
        )
        # Resolve the web-account scope before accepting failure reports too;
        # an older Windows process must not mark an unbound snapshot as a web
        # configuration failure after scoped sync has been enabled.
        bound_group_id_set = set(
            remote_store.bound_group_ids(
                db, client_id, known_group_ids, local_group_ids
            )
        )
        apply_failures = [
            item
            for item in apply_failures
            if isinstance(item, dict)
            and str(item.get("group_id", "")).strip() in bound_group_id_set
        ]
        if protected_heartbeat:
            # Keep existing group rows visibly online without accepting any
            # partial local projection.  This touches only liveness; queued
            # web revisions and refresh hints remain unchanged.
            if auth_source_complete:
                remote_store.touch_client_heartbeat(db, client_id)
            else:
                remote_store.touch_client_heartbeat(
                    db, client_id, mark_auth_unverified=True
                )
        reported_failures = remote_store.record_bot_sync_failures(
            db, client_id, apply_failures
        )
        console_settings = get_console_settings(db)
        accepted_console_events = 0
        accepted_console_event_ids: list[str] = []
        if console_settings["enabled"]:
            # ``return_event_ids`` was added after the first Windows client
            # implementation.  Keep the exchange compatible with an older
            # store (and with integrations/mocks) that still returns only an
            # integer accepted-count instead of the newer ID list.
            ingested_console_events = remote_store.ingest_console_events(
                db,
                client_id,
                console_events,
                retention=console_settings["retention"],
                message_content_enabled=console_settings["messages_enabled"],
                return_event_ids=True,
            )
            if isinstance(ingested_console_events, int) and not isinstance(
                ingested_console_events, bool
            ):
                accepted_console_events = max(0, ingested_console_events)
            elif isinstance(ingested_console_events, (list, tuple, set)):
                accepted_console_event_ids = [
                    str(event_id)
                    for event_id in ingested_console_events
                    if str(event_id).strip()
                ]
                accepted_console_events = len(accepted_console_event_ids)
        # A protected heartbeat has no trustworthy local inventory, therefore
        # it must not consume a missing/refresh hint.  The durable request stays
        # in MySQL for the first complete exchange after the local read is
        # repaired.
        if protected_heartbeat:
            missing_group_ids = []
            refresh_group_ids = []
        else:
            missing_group_ids = remote_store.missing_bot_group_ids(
                db, known_group_ids
            )
            refresh_group_ids = remote_store.requested_group_refresh_ids(
                db, client_id, known_group_ids
            )
        # Return the durable web-account scope so Windows can stop sending
        # configuration/runtime/message data for local groups that nobody has
        # claimed through the portal.  IDs only are returned; card values and
        # configuration remain on their existing authenticated paths.
        bound_group_ids = sorted(bound_group_id_set)
        claimable_group_ids = sorted(remote_store.claimable_group_ids(db, client_id))
        runtime_accepted_group_ids = sorted(stored_runtime_groups & bound_group_id_set)
        # A member-detail view may discover that Linux retained fewer message
        # rows than Windows still has in its local cache.  Return those small
        # durable replay requests only to the owning Windows client; no member
        # content travels in this response.
        message_cache_replay_requests = remote_store.pending_group_message_history_replays(
            db, client_id, bound_group_ids
        )
        # Even if an administrator left an old pending revision or refresh flag
        # on an unbound snapshot, never route that work to Windows.  It remains
        # durable and becomes eligible automatically if the group is claimed
        # by a web account later.
        changes = [
            item
            for item in changes
            if isinstance(item, dict)
            and str(item.get("group_id", "")).strip() in bound_group_id_set
        ]
        missing_group_ids = [
            group_id for group_id in missing_group_ids if group_id in bound_group_id_set
        ]
        refresh_group_ids = [
            group_id for group_id in refresh_group_ids if group_id in bound_group_id_set
        ]
        response = {
            "status": "ok",
            # The Windows execution client has no separate portal URL field
            # in the web UI.  Carry the public origin from this authenticated
            # exchange so a reverse-proxied deployment can update it without
            # manual Windows editing.
            "portal_url": str(public_origin or "").strip().rstrip("/"),
            "changes": changes,
            "console_events": accepted_console_events,
            # Explicit IDs make client retries safe when the HTTP response
            # was lost after the database transaction already committed.
            "accepted_console_event_ids": accepted_console_event_ids,
            "reported_failures": reported_failures,
            "missing_group_ids": missing_group_ids,
            "refresh_group_ids": refresh_group_ids,
            "bound_group_ids": bound_group_ids,
            # Alias used by the newer Windows client wording.
            "managed_group_ids": bound_group_ids,
            "runtime_accepted_group_ids": runtime_accepted_group_ids,
            "message_cache_replay_requests": message_cache_replay_requests,
            "claimable_group_ids": claimable_group_ids,
            "console": {
                "enabled": console_settings["enabled"],
                "messages_enabled": console_settings["messages_enabled"],
            },
            "runner": get_runner_deployment(db),
            # Source-service credentials remain Linux-admin only. This
            # authenticated Windows heartbeat is the sole route that carries
            # music source and card-signer settings to the execution client.
            "music_source_services": get_music_source_services(
                db, portal_settings, include_secrets=True
            ),
            "source_protected": protected_heartbeat,
            "config_source_complete": config_source_complete,
            "auth_source_complete": auth_source_complete,
            "game_auth_source_complete": game_auth_source_complete,
            "sync_scope_complete": bool(sync_scope_complete),
            "execution_control": execution_control,
            # Internal post-commit work consumed by the API route. It never
            # reaches Windows or browser clients.
        }
        db.commit()
        return response
    except Exception:
        # Do not return a failed worker connection to the pool with an open
        # transaction.  This also makes the next bot heartbeat retry cleanly.
        db.rollback()
        raise
    finally:
        db.close()


def _process_sync_heartbeat(
    client_id: str,
) -> dict:
    """Persist client liveness without waiting for group-scoped database rows."""
    db = get_session_factory()()
    try:
        record_execution_client(db, client_id)
        execution_control = execution_control_for_client(db, client_id)
        db.commit()
        if not execution_control["client_allowed"]:
            return {
                "status": "ok",
                "blocked": True,
                "client_id": client_id,
                "execution_control": execution_control,
                "touched": 0,
            }
        return {
            "status": "ok",
            "client_id": client_id,
            "touched": 0,
            "execution_control": execution_control,
        }
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _process_sync_heartbeat_details(
    client_id: str,
    game_auth: list,
    game_auth_source_complete: bool,
) -> None:
    db = get_session_factory()()
    try:
        remote_store.touch_client_liveness(db, client_id)
        if game_auth_source_complete:
            # Only reconcile this worker's previously accepted cards. New
            # groups go through the scoped exchange and its client checks.
            inventory = {
                str(item["group_id"]): item["auth"] for item in game_auth
                if isinstance(item, dict) and item.get("group_id") and isinstance(item.get("auth"), dict)
            }
            owned = db.scalars(
                select(GameAuthorization.group_id).where(
                    GameAuthorization.client_id == client_id,
                    GameAuthorization.state != "missing",
                )
            ).all()
            for group_id in owned:
                remote_store.apply_game_authorization_heartbeat(
                    db, client_id, group_id, inventory.get(group_id, {"state": "missing"})
                )
        db.commit()

    except Exception:
        db.rollback()
        logger.warning(
            "Windows 心跳辅助同步失败，客户端在线状态已独立保存 client=%s",
            client_id,
            exc_info=True,
        )
    finally:
        db.close()


def _process_sync_ack(client_id: str, groups: list) -> dict:
    """Apply a Windows ACK in the same worker-thread transaction boundary."""

    db = get_session_factory()()
    try:
        applied = remote_store.acknowledge_bot_changes(
            db, client_id, groups, return_details=True
        )
        db.commit()
        if isinstance(applied, dict):
            return {"status": "ok", **applied}
        return {"status": "ok", "applied": applied}
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _process_member_directory_upload(
    client_id: str,
    group_id: str,
    members: list[dict],
    levels_pending: bool = False,
    snapshot_complete: bool = True,
    expected_count: int = 0,
) -> dict:
    """Persist a Windows member refresh through the dedicated fast path."""

    last_error: Exception | None = None
    for attempt in range(3):
        db = get_session_factory()()
        try:
            stored = remote_store.store_runtime_members(
                db,
                client_id,
                group_id,
                members,
                levels_pending=levels_pending,
                snapshot_complete=snapshot_complete,
                expected_count=expected_count,
            )
            if stored <= 0:
                db.rollback()
                return {
                    "status": "rejected",
                    "code": "group_client_not_bound",
                    "stored_count": 0,
                }
            db.commit()
            return {"status": "ok", "stored_count": stored}
        except Exception as exc:
            db.rollback()
            last_error = exc
            if not _is_retryable_sync_storage_error(exc) or attempt >= 2:
                logger.exception(
                    "成员目录写入失败 client=%s group=%s attempt=%s",
                    str(client_id)[:64],
                    str(group_id)[:32],
                    attempt + 1,
                )
                break
            sleep(0.20 * (attempt + 1))
        finally:
            db.close()
    return {
        "status": "error",
        "code": "member_directory_storage_busy"
        if _is_retryable_sync_storage_error(last_error or Exception())
        else "member_directory_storage_failed",
        "stored_count": 0,
    }


def _portal_group_upload_allowed(group_id: str) -> bool:
    """Check group authorization before a large runtime upload is queued."""

    db = get_session_factory()()
    try:
        return remote_store.has_group_access(db, group_id)
    finally:
        db.close()


def _process_message_cache_upload(
    client_id: str,
    group_id: str,
    messages: list[dict],
    scope_type: str = "group",
    scope_id: str = "",
    complete_user_id: str = "",
    complete_count: int = 0,
) -> dict:
    """Merge a small Windows message batch without waiting for exchange."""

    last_error: Exception | None = None
    for attempt in range(3):
        db = get_session_factory()()
        try:
            if scope_type == "private":
                stored = remote_store.store_private_message_events(
                    db, client_id, scope_id, messages
                )
            elif messages:
                stored = remote_store.store_runtime_message_events(
                    db, client_id, group_id, messages
                )
            else:
                stored = remote_store.store_runtime_messages(
                    db,
                    client_id,
                    group_id,
                    messages,
                    complete_user_id=complete_user_id,
                    complete_count=complete_count,
                )
            if stored <= 0:
                db.rollback()
                return {
                    "status": "rejected",
                    "code": "group_client_not_bound",
                    "stored_count": 0,
                }
            db.commit()
            return {"status": "ok", "stored_count": stored}
        except Exception as exc:
            db.rollback()
            last_error = exc
            if not _is_retryable_sync_storage_error(exc) or attempt >= 2:
                logger.exception(
                    "消息缓存写入失败 client=%s group=%s attempt=%s",
                    str(client_id)[:64],
                    str(group_id)[:32],
                    attempt + 1,
                )
                break
            sleep(0.20 * (attempt + 1))
        finally:
            db.close()
    return {
        "status": "error",
        "code": "message_cache_storage_busy"
        if _is_retryable_sync_storage_error(last_error or Exception())
        else _sync_storage_failure_code("message_cache_storage_failed", last_error),
        "stored_count": 0,
    }


def _archive_group_databases(owner_id: int, group_id: str) -> None:
    with get_session_factory()() as db:
        try:
            ensure_existing_archived(db, owner_id, group_id)
            db.commit()
        except Exception:
            db.rollback()
            logger.warning(
                "Game database archive backfill deferred group=%s",
                group_id,
                exc_info=True,
            )


def _process_group_refresh_request(
    group_id: str,
    user_id: int,
    ip_address: str = "",
    user_agent: str = "",
) -> dict[str, Any]:
    """Persist one pull request in a short, isolated database transaction.

    The browser route is asynchronous because it has to parse a CSRF form, but
    the remote-store adapter is synchronous and may wait on a MySQL row lock
    while a Windows heartbeat is applying/ACKing a revision.  Running this
    tiny transaction in the thread pool keeps the event loop responsive and
    makes the button return a flash message instead of appearing to hang at a
    reverse-proxy timeout.  The locked read also makes two quick clicks
    idempotent: only the first one creates an audit row and flips the durable
    refresh flag.
    """

    db = get_session_factory()()
    try:
        snapshot = remote_store.get_snapshot(db, group_id, for_update=True, with_config=False)
        targets = remote_store.group_sync_client_ids(db, group_id)
        requested_at = getattr(snapshot, "refresh_requested_at", None)
        if (
            snapshot is not None
            and snapshot.refresh_requested
            and requested_at
            and (utcnow() - requested_at).total_seconds() < 15
        ):
            db.rollback()
            return {"requested": 0, "already_pending": True, "client_ids": targets}

        requested = remote_store.request_group_refresh(db, [group_id])
        if requested:
            db.add(
                AuditLog(
                    user_id=user_id,
                    group_id=group_id,
                    action="portal_sync_refresh_requested",
                    summary="请求 Windows 重新同步当前分群配置",
                    changes={"refresh_requested": True},
                    ip_address=str(ip_address or "")[:64],
                    user_agent=str(user_agent or "")[:1000],
                )
            )
        db.commit()
        return {
            "requested": int(requested),
            "already_pending": False,
            "client_ids": targets,
        }
    except IntegrityError:
        # Two browser tabs can request the first snapshot at the same time.
        # The unique group key lets one transaction win; turn the losing
        # insert into the same idempotent "already queued" result instead of
        # returning a generic 500/timeout page.
        db.rollback()
        existing = remote_store.get_snapshot(db, group_id, with_config=False)
        if existing is not None and bool(existing.refresh_requested):
            return {
                "requested": 0,
                "already_pending": True,
                "client_ids": remote_store.group_sync_client_ids(db, group_id),
            }
        raise
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _process_group_config_pull_request(group_id: str, client_id: str) -> dict[str, Any]:
    db = get_session_factory()()
    try:
        result = remote_store.request_group_config_pull(db, group_id, client_id)
        if result.get("status") == "ok":
            db.commit()
        else:
            db.rollback()
        return result
    except Exception:
        db.rollback()
        raise
    finally:
        db.close()


def _static_asset_version() -> str:
    """Return a cache key that changes whenever shipped browser assets change.

    Nginx deliberately caches ``/static`` responses for a week.  A fixed
    query string here meant that an upgraded portal could still render using
    an old stylesheet, which in turn made the desktop sidebar look like a
    vertical page.  Hashing the small, local assets at process startup keeps
    immutable caching fast while making every changed release unambiguous.
    """

    digest = hashlib.sha256()
    for asset_name in (
        "app.css", "app.js", "ai-settings.js", "bunker-calculator.js", "ai-sources.js", "form-validation.js", "rcon-settings.js", "workspace.css", "workspace.js", "workspace-icons.svg",
    ):
        asset_path = BASE_DIR / "static" / asset_name
        digest.update(asset_name.encode("ascii"))
        try:
            digest.update(asset_path.read_bytes())
        except OSError:
            # StaticFiles will provide the normal 404 if an operator deploys
            # an incomplete tree.  Do not hide that cause behind app startup.
            digest.update(b"missing")
    return digest.hexdigest()[:16]


templates = Jinja2Templates(directory=str(BASE_DIR / "templates"))
templates.env.globals["display_value"] = display_value
templates.env.globals["rcon_endpoint_fields"] = RCON_ENDPOINT_FIELDS
templates.env.globals["rcon_signin_fields"] = RCON_SIGNIN_FIELDS
templates.env.globals["signin_schedules"] = dict(SIGNIN_SCHEDULE_CHOICES)
templates.env.globals["rcon_routes"] = RCON_ROUTES
templates.env.globals["steam_binding_fields"] = STEAM_BINDING_FIELDS
templates.env.globals["group_navigation"] = group_navigation
templates.env.globals["feature_labels"] = FEATURE_LABELS
try:
    from ai_connections import resolve_connection
    from ai_knowledge import SCUM_REFERENCES, custom_references
    from ai_personas import PERSONA_PRESETS, validate_persona_settings
    from ai_providers import API_PRESETS, api_identity, validate_model_name
except ImportError:
    from ..ai_connections import resolve_connection
    from ..ai_knowledge import SCUM_REFERENCES, custom_references
    from ..ai_personas import PERSONA_PRESETS, validate_persona_settings
    from ..ai_providers import API_PRESETS, api_identity, validate_model_name
templates.env.globals["ai_api_presets"] = API_PRESETS
templates.env.globals["ai_persona_presets"] = PERSONA_PRESETS
templates.env.globals["ai_game_references"] = SCUM_REFERENCES


_CONSOLE_DISPLAY_TIMEZONE = timezone(timedelta(hours=8))


def _console_event_time(value: object) -> str:
    """Render legacy/null UTC CMD timestamps in the portal's local timezone."""
    formatter = getattr(value, "strftime", None)
    if not callable(formatter):
        return "-"
    try:
        if getattr(value, "tzinfo", None) is None:
            value = value.replace(tzinfo=timezone.utc)
        return str(
            value.astimezone(_CONSOLE_DISPLAY_TIMEZONE).strftime("%m-%d %H:%M:%S")
        )
    except (AttributeError, TypeError, ValueError, OverflowError):
        return "-"


templates.env.globals["console_event_time"] = _console_event_time
templates.env.globals["static_asset_version"] = _static_asset_version()


def _parse_console_datetime_filter(value: object) -> datetime | None:
    """Interpret a browser ``datetime-local`` query as China local time.

    Runtime events are stored as naive UTC in MySQL/SQLite.  Keeping this
    conversion at the HTTP boundary means ``remote_store`` remains usable by
    API callers that already provide UTC datetimes.
    """

    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        parsed = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if parsed.tzinfo is None:
        parsed = parsed.replace(tzinfo=_CONSOLE_DISPLAY_TIMEZONE)
    return parsed.astimezone(timezone.utc).replace(tzinfo=None)


def _pagination_context(
    request: Request,
    total: int,
    *,
    page_param: str = "page",
    page_size: int = DEFAULT_PAGE_SIZE,
    anchor: str = "",
    page_path: str | None = None,
) -> dict:
    """Build one safe, filter-preserving pager for a rendered portal page.

    Keeping the page number separate for each table avoids a console-log pager
    changing a customer's feedback or group-list page.  Query parameters are
    reconstructed from the current request instead of trusting a browser
    supplied URL, and only the current route path is used in generated links.
    """

    current = parse_page(request.query_params.get(page_param))
    pager = pagination_metadata(total, current, page_size)
    base_params = [
        (key, value)
        for key, value in request.query_params.multi_items()
        if key != page_param
    ]

    def page_url(page: int) -> str:
        query = urlencode([*base_params, (page_param, str(page))], doseq=True)
        location = page_path or request.url.path
        if query:
            location = f"{location}?{query}"
        return f"{location}{anchor}" if anchor else location

    pager["links"] = [
        {
            "number": number,
            "url": page_url(number) if number else "",
            "current": number == pager["page"],
        }
        for number in pager["page_numbers"]
    ]
    pager["previous_url"] = (
        page_url(pager["previous_page"]) if pager["previous_page"] else ""
    )
    pager["next_url"] = page_url(pager["next_page"]) if pager["next_page"] else ""
    return pager


def _accepts_gzip(header: str) -> bool:
    for encoding in header.lower().split(","):
        match = re.fullmatch(r"gzip(?:\s*;\s*q\s*=\s*(0(?:\.\d{0,3})?|1(?:\.0{0,3})?))?", encoding.strip())
        if match and float(match[1] or "1") > 0:
            return True
    return False


def _gift_inventory_context(request, group_id, stock, db, *, can_view, can_edit, page_path):
    from .gift_stock import INVENTORY_PAGE_SIZE, inventory_page
    from .services import gift_purchase_report

    shelf = request.query_params.get("gift_shelf", "all")
    if shelf not in ("on", "off"):
        shelf = "all"
    products, selected, counts, rows = None, "", {"all": 0, "on": 0, "off": 0}, []
    revision, page_revision, reuse_catalog = "", "", False
    if can_view:
        try:
            report = gift_purchase_report(group_id, stock, db)
            # Product actions depend on the session and edit permission as well as stock and receipts.
            data = json.dumps([group_id, ensure_csrf_token(request.session), can_edit, stock, report],
                              ensure_ascii=False, separators=(",", ":"))
            revision = hashlib.sha256(data.encode("utf-8")).hexdigest()
            reuse_catalog = (request.method == "GET" and request.headers.get("X-Gift-Inventory") == "1"
                             and request.headers.get("X-Gift-Catalog") == revision)
            page_revision = hashlib.sha256((revision + "\n" + request.url.query).encode("utf-8")).hexdigest()
            if reuse_catalog and request.headers.get("If-None-Match") == f'W/"{page_revision}"':
                return {"gift_not_modified": True, "gift_page_revision": page_revision}
            products, selected, counts, rows = inventory_page(
                stock, report, request.query_params.get("gift_product"), shelf, request.query_params.get("gift_page"),
                include_catalog=not reuse_catalog)
        except ValueError:
            revision, page_revision, reuse_catalog = "", "", False  # Render the catalog read error.
    pagination = _pagination_context(request, counts[shelf], page_param="gift_page", page_size=INVENTORY_PAGE_SIZE,
                                     anchor="#feature-gift_stock", page_path=page_path)
    for card in rows:
        card["time_text"] = _format_runtime_timestamp(card["uploaded_at"], "历史未记录", seconds=True)
    return dict(gift_products=products, gift_rows=rows, gift_counts=counts, gift_filter=shelf,
                gift_product_filter=selected, gift_pagination=pagination, gift_catalog_revision=revision,
                gift_reuse_catalog=reuse_catalog, gift_page_revision=page_revision)


def _signin_return_suffix(form, anchor: str) -> str:
    prefix = anchor[1:].removesuffix("-records")
    page = parse_page(form.get("return_page"))
    query = str(form.get("return_filter") or "").strip()[:80]
    params = {}
    if query:
        params[prefix.replace("-", "_") + "_filter"] = query
    if page > 1:
        params[prefix + "_page"] = page
    return ("?" + urlencode(params) if params else "") + anchor


def _signin_identity(row):
    return tuple(row.get(key, "") for key in ("user_id", "sign_date", "profile_id", "record_id"))


def _signin_record_view(row, requests, errors):
    request_id = requests.get(_signin_identity(row))
    failure = errors.get(request_id) if request_id else ""
    currency = {"amount": "熊币", "coins": "金币", "fragments": "碎片"}.get(
        row.get("reward_field"), "游戏奖励"
    )
    reward = row.get("reward", 0)
    reward_text = {
        "local": f"{reward} 积分",
        "card": "卡密 × 1",
        "rcon": f"{reward} {currency}",
    }.get(row.get("backend"), "历史记录")
    return {
        **row,
        "reward_text": reward_text,
        "time_text": _format_runtime_timestamp(row.get("created_at"), "", seconds=True),
        "reset_pending": bool(request_id and not failure),
        "reset_error": failure,
    }


def _signin_record_panels(request, records, actions, reset_errors):
    requests = {
        _signin_identity(action): action["request_id"]
        for action in actions
        if action["action"] == "reset_signin_mirror"
    }
    panels = []
    for game, prefix in ((False, "signin"), (True, "rcon-signin")):
        anchor = prefix + "-records"
        filter_key = prefix.replace("-", "_") + "_filter"
        query = request.query_params.get(filter_key, "").strip()[:80]
        needle = query.casefold()
        search_keys = (
            "user_id",
            "user_name",
            "sign_date",
            "profile_id",
            "profile_name",
            "record_id",
        )
        if game:
            search_keys += ("steam_id", "reward_order")
        channel_rows = []
        for row in records:
            if not isinstance(row, dict):
                continue
            if _is_game_signin(row) == game:
                channel_rows.append(row)
        channel_rows.sort(
            key=lambda row: (row["sign_date"], row.get("created_at") or 0), reverse=True
        )
        matches = channel_rows
        if needle:
            matches = [
                row
                for row in channel_rows
                if any(
                    needle in str(row.get(key, "")).casefold() for key in search_keys
                )
                or needle
                in _format_runtime_timestamp(row.get("created_at"), "", seconds=True)
            ]
        pagination = _pagination_context(
            request,
            len(matches),
            page_param=prefix + "_page",
            page_size=25,
            anchor="#" + anchor,
        )
        first = (pagination["page"] - 1) * pagination["page_size"]
        panels.append(
            {
                "game": game,
                "anchor": anchor,
                "filter_key": filter_key,
                "query": query,
                "pagination": pagination,
                "rows": [
                    _signin_record_view(row, requests, reset_errors)
                    for row in matches[first : first + pagination["page_size"]]
                ],
                "recent": [
                    _signin_record_view(row, requests, reset_errors)
                    for row in channel_rows[:3]
                ],
                "limited": len(records) >= 5000,
            }
        )
    return panels


class SyncAuthenticationError(PermissionError):
    """Raised when a machine-to-machine portal request has no valid token."""


class SyncQueueBusy(RuntimeError):
    """A bounded sync queue could not admit another database writer."""


# The identity is persisted by the Windows plugin and is used to scope
# pending revisions and reply assets.  Keep the grammar intentionally small:
# it is never a user-facing name and accepting arbitrary whitespace or URL
# punctuation makes mismatched clients look like intermittent sync failures.
_SYNC_CLIENT_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


def _sync_client_id_error(code: str, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail, "code": code}, status_code=400)


def _extract_sync_client_id(
    request: Request, payload: dict | None = None
) -> tuple[str | None, JSONResponse | None]:
    """Validate the stable Windows client identity used by sync endpoints.

    Older clients may send the identity in only one location, so a valid
    header *or* payload value is sufficient.  When both are present they must
    match exactly; silently preferring one lets a bad proxy/header rewrite
    attach an ACK to another Windows installation.
    """

    header_value = request.headers.get("x-joker-client")
    payload_value = payload.get("client_id") if isinstance(payload, dict) else None
    values: list[tuple[str, str]] = []
    for source, raw_value in (("header", header_value), ("payload", payload_value)):
        if raw_value is None:
            continue
        if not isinstance(raw_value, str):
            return None, _sync_client_id_error(
                "sync_client_invalid", "同步客户端标识格式无效"
            )
        value = raw_value.strip()
        # Treat an omitted/blank optional source as absent.  A blank value in
        # both locations still fails below, while a valid value in the other
        # source preserves compatibility with older plugin builds.
        if not value:
            continue
        if not _SYNC_CLIENT_ID_RE.fullmatch(value):
            return None, _sync_client_id_error(
                "sync_client_invalid", "同步客户端标识格式无效"
            )
        values.append((source, value))

    if not values:
        return None, _sync_client_id_error(
            "sync_client_missing", "缺少同步客户端标识"
        )
    if len(values) == 2 and values[0][1] != values[1][1]:
        return None, _sync_client_id_error(
            "sync_client_mismatch", "同步客户端标识不一致"
        )
    return values[0][1], None


FEEDBACK_CATEGORIES = {
    "portal": "网页使用",
    "sync": "Windows 同步",
    "group": "群管功能",
    "license": "授权/卡密",
    "other": "其他建议",
}
FEEDBACK_STATUSES = {
    "new": "待处理",
    "processing": "处理中",
    "resolved": "已解决",
    "rejected": "不处理",
}


def _redirect(path: str) -> RedirectResponse:
    """Create a same-origin redirect without trusting a public host header.

    The portal is normally behind Nginx/CDN.  Keep every application redirect
    root-relative so a proxy's origin IP, a stale ``Host`` header, or an
    accidental future call site cannot turn a normal form redirect into a
    public domain-to-IP jump.
    """
    return RedirectResponse(validate_root_relative_redirect(path), status_code=303)


def _flash(request: Request, message: str, category: str = "info") -> None:
    messages = list(request.session.get("flashes", []))
    messages.append({"message": message, "category": category})
    request.session["flashes"] = messages[-5:]


def _template_context(request: Request, user: User | None = None, **kwargs):
    context = {
        "request": request,
        "portal_name": request.app.state.settings.portal_name,
        "csrf_token": ensure_csrf_token(request.session),
        "flashes": request.session.pop("flashes", []),
        "current_user": user,
        "current_year": datetime.now().year,
        # This opaque ID lets an administrator locate the matching traceback
        # without exposing a database error, URL, sync token, or group config
        # in the browser.  It is also returned as an HTTP response header.
        "request_id": getattr(request.state, "request_id", ""),
        # _current_user resolves a database-backed preference once per
        # request.  Anonymous pages intentionally keep the built-in theme.
        "theme": getattr(
            request.state,
            "portal_theme",
            {"mode": "auto", "day_url": "", "night_url": ""},
        ),
    }
    context.update(kwargs)
    return context


def _fallback_group_view(group_id: str) -> dict:
    """Build a renderable read-only view when one legacy row is malformed."""

    return {
        "config": {"group_id": str(group_id), "features": {}},
        "powered_on": False,
        "features": [
            {
                "spec": spec,
                "values": {field.key: field.default for field in spec.fields},
            }
            for spec in FEATURE_BY_KEY.values()
        ],
        "auth": {
            "state": "missing",
            "active": False,
            "expire": 0,
            "expire_text": "authorization unavailable",
        },
        "timed_messages": [],
        "replies": [],
        "sub_admins": [],
        "player_replies": [],
        "blacklist_summary": {
            "available": False,
            "message": "等待 Windows 同步黑名单数据；运行时记录不会上传到 Linux。",
            "total": 0,
            "active": 0,
            "entries": [],
        },
        "stats_summary": {
            "available": False,
            "message": "等待 Windows 同步统计数据；运行时用户数据不会上传到 Linux。",
            "group": {"total_users": 0, "today_signins": 0, "total_points": 0, "avg_points": 0},
            "ranking": [],
        },
        "sync": {
            "online": False,
            "pending": False,
            "status": "unknown",
            "connection_state": "offline",
            "badge": "sync state unavailable",
            "text": "sync state unavailable",
            "display_text": "sync state unavailable",
            "detail": "The group view was loaded with safe defaults; check joker-web logs.",
            "revision": 0,
            "applied_revision": 0,
            "last_seen_at": None,
            "last_seen_text": "",
            "refresh_requested": False,
        },
    }


def _current_user(request: Request, db: Session) -> User | None:
    raw_id = request.session.get("user_id")
    try:
        user_id = int(raw_id)
    except (TypeError, ValueError):
        return None
    user = db.get(User, user_id)
    if user is None or not user.is_active:
        request.session.clear()
        return None
    if not user.is_admin and not user_has_login_entitlement(db, user):
        # A deleted current group card revokes portal access without deleting
        # the independently-owned username, password, or audit history.
        request.session.clear()
        _flash(
            request,
            "账号绑定的群聊卡密已删除或授权已撤销，暂时不能登录。请联系管理员重新授权。",
            "warning",
        )
        return None
    if getattr(request.state, "portal_theme_user_id", None) != user.id:
        request.state.portal_theme = theme_service.get_theme_context(db, user)
        request.state.portal_theme_user_id = user.id
    return user


def _role_home(user: User | None) -> str:
    """Return the canonical landing page for a signed-in account."""
    if user is None:
        return "/user/login"
    return "/admin" if user.is_admin else "/user"


def _auth_prefix(request: Request) -> str:
    """Canonical auth namespace used by the current request."""
    return "/admin" if request.url.path == "/admin" or request.url.path.startswith("/admin/") else "/user"


def _group_path(user: User, group_id: str, fragment: str = "") -> str:
    prefix = "/admin/groups" if user.is_admin else "/user/groups"
    return f"{prefix}/{quote(group_id)}{fragment}"


def _require_user(request: Request, db: Session) -> User | RedirectResponse:
    user = _current_user(request, db)
    admin_area = request.url.path == "/admin" or request.url.path.startswith("/admin/")
    user_area = request.url.path == "/user" or request.url.path.startswith("/user/")
    if user is not None and admin_area and not user.is_admin:
        _flash(request, "管理员页面仅限管理员账号访问", "error")
        return _redirect("/user")
    if user is not None and user_area and user.is_admin:
        _flash(request, "管理员账号请使用管理后台", "info")
        return _redirect("/admin")
    if user is None and admin_area:
        _flash(request, "请先登录管理员账号", "warning")
        return _redirect("/admin/login")
    if user is None:
        _flash(request, "请先登录", "warning")
        return _redirect("/user/login")
    return user


def _require_customer(request: Request, db: Session) -> User | RedirectResponse:
    """Authenticate the customer portal without allowing an admin session in.

    ``_require_user`` is intentionally shared by the two group namespaces,
    where an administrator may inspect a group through ``/admin/groups``.
    Customer-only actions use this narrower guard so a future route cannot
    accidentally expose customer registration, card claiming, feedback, or
    customer sync controls to an administrator session.
    """

    user = _require_user(request, db)
    if isinstance(user, RedirectResponse):
        return user
    if user.is_admin:
        _flash(request, "管理员账号请使用管理后台", "info")
        return _redirect("/admin")
    return user


def _require_admin(request: Request, db: Session) -> User | RedirectResponse:
    user = _current_user(request, db)
    if user is None:
        _flash(request, "请先登录管理员账号", "warning")
        return _redirect("/admin/login")
    if not user.is_admin:
        _flash(request, "仅后台管理员可以访问该页面", "error")
        return _redirect("/user")
    return user


async def _validated_form(request: Request):
    form = await request.form()
    if not valid_csrf(request.session, form.get("csrf_token")):
        raise PortalError("页面已过期，请刷新后重新提交")
    return form


def _form_checkbox(form: object, name: str, default: bool = False) -> bool:
    """Read a checkbox with the common hidden-off + checked-on form shape."""

    getlist = getattr(form, "getlist", None)
    values = getlist(name) if callable(getlist) else []
    if not values:
        getter = getattr(form, "get", None)
        value = getter(name, None) if callable(getter) else None
        values = [] if value is None else [value]
    if not values:
        return default
    return any(
        str(value or "").strip().lower() in {"on", "1", "true", "yes"}
        for value in values
    )


def _group_edit_status(
    group_id: str,
    db: Session,
    *,
    auth: dict | None = None,
    sync: dict | None = None,
) -> tuple[bool, str]:
    """Return whether a group may be changed from the portal.

    Remote mode stores a durable web revision in the portal database.  A
    disconnected Windows client can apply that revision on its next
    heartbeat, so transport liveness must not make the web form read-only.
    Only an authoritative local-source protection state blocks writes; those
    states mean Windows explicitly withheld or removed the group projection
    and accepting edits could target the wrong local group.
    """

    try:
        auth_state = auth if isinstance(auth, dict) else authorization_state(group_id, db)
    except Exception:
        try:
            db.rollback()
        except Exception:
            logger.debug("Unable to rollback after group authorization read failure", exc_info=True)
        logger.exception("Unable to read group authorization group_id=%s", group_id)
        return False, "分群授权状态暂时无法读取，请刷新页面后重试。"
    if not remote_data_mode():
        if not bool(auth_state.get("active")):
            return False, "该群授权无效，不能执行配置变更或开关机。"
        return True, ""

    # In remote mode the sync/source diagnostic must take precedence over the
    # projected authorization flag.  During a partial Windows read the portal
    # deliberately marks the card as ``unverified`` (inactive) to fail closed;
    # checking ``active`` first used to hide the real communication problem and
    # made the group page say only “授权无效” while the bot was online.
    sync_state = sync if isinstance(sync, dict) else None
    if sync_state is None:
        try:
            snapshot = remote_store.get_sync_snapshot(db, group_id)
            try:
                offline_after = Settings.from_env().offline_after_seconds
            except Exception:
                offline_after = 180
            sync_state = remote_store.sync_state(
                snapshot,
                offline_after,
                get_execution_client_last_seen(
                    db, getattr(snapshot, "client_id", "")
                ),
                client_states=remote_store.list_sync_client_states(db, [str(group_id)]).get(str(group_id), []),
            )
        except Exception:
            try:
                db.rollback()
            except Exception:
                logger.debug("Unable to rollback after group sync state read failure", exc_info=True)
            logger.exception("Unable to read group sync state group_id=%s", group_id)
            return False, "分群同步状态暂时无法读取，请刷新页面后重试。"
    if not isinstance(sync_state, dict):
        return False, "分群同步状态格式无效，请先让 Windows 完成一次同步。"
    if str(sync_state.get("status", "") or "") == "unavailable":
        return (
            False,
            "Windows 已报告本地不存在此分群配置或授权，当前只能查看；"
            "恢复 Windows 本地配置/授权并完成同步后再保存。",
        )
    if str(sync_state.get("status", "") or "") in {"protected", "partial"}:
        return (
            False,
            (
                "Windows 已连接网页，但本地授权正在重新验证；为避免旧卡密继续生效，"
                "当前只能查看。请先修复 Windows 授权数据读取不完整的问题后再保存。"
                if str(sync_state.get("status", "") or "") == "partial"
                else "Windows 已连接网页，但本地群配置或授权读取不完整；为避免双端覆盖，"
                "当前只能查看。请先修复 Windows 本地数据读取后再保存。"
            ),
        )
    if not bool(auth_state.get("active")):
        return False, "该群授权无效，不能执行配置变更或开关机。"
    return True, ""


def _is_game_signin(record: dict) -> bool:
    return record.get("backend") == "rcon" or str(record.get("profile_id", "")).startswith("~rcon")


def _rcon_edit_status(group_id: str, db: Session) -> tuple[bool, str]:
    if has_group_rcon_access(group_id, db):
        return True, ""
    return False, "本群 RCON 授权未开通或已过期，请激活 RCON 授权码或联系站点管理员。"


def _filter_runtime_access(runtime: dict, *, rcon: bool, group: bool) -> dict:
    if group and rcon:
        return runtime
    result = dict(runtime) if group else {}
    for key in ("operations", "errors"):
        panel = runtime.get(key) or {}
        rows = [
            row for row in panel.get("recent", []) if isinstance(row, dict)
            and (rcon if row.get("domain") == "rcon" else group)
        ]
        result[key] = {**panel, "recent": rows} if group else {"recent": rows}
    return result


def _rcon_only_view(group_id: str, view: dict) -> dict:
    """Build a limited view for an account registered with a game card."""
    result = _fallback_group_view(group_id)
    for key in ("group_display_name", "sync", "execution_bindings", "runtime_panels"):
        if key in view:
            result[key] = view[key]
    result["features"] = []
    for item in view.get("features", []):
        key = item["spec"].key
        if key in {"rcon", "bunker_calculator", "gift_stock"}:
            result["features"].append(item)
        elif key == "stats":
            values = {k: v for k, v in item["values"].items() if k in STEAM_BINDING_FIELDS}
            result["features"].append({**item, "values": values})
    result["group_command_groups"] = [
        item for item in view.get("group_command_groups", []) if item.get("domain") == "rcon"
    ]
    result["sub_admins"] = [
        {"user_id": admin["user_id"], "permissions": ["rcon"]}
        for admin in view.get("sub_admins", []) if "rcon" in (admin.get("permissions") or [])
    ]
    stats = view.get("stats_summary") or {}
    for key in ("steam_bindings", "signin_records", "signin_records_reported", "reset_errors"):
        if key in stats:
            result["stats_summary"][key] = stats[key]
    config = view.get("config") or {}
    result["config"]["features"]["gift_stock"] = (config.get("features") or {}).get("gift_stock", {})
    result["config"]["portal_actions"] = config.get("portal_actions", [])
    return result


def _owned_group_or_redirect(
    request: Request,
    db: Session,
    user: User,
    group_id: str,
    require_active: bool = False,
    *,
    rcon: bool = False,
):
    route_path = request.url.path
    if route_path.startswith("/admin/") and not user.is_admin:
        _flash(request, "管理员页面仅限管理员账号访问", "error")
        return _redirect("/user")
    if route_path.startswith("/user/") and user.is_admin:
        _flash(request, "管理员账号请使用管理后台", "info")
        return _redirect("/admin")
    access = get_user_group(db, user.id, group_id)
    if user.is_admin:
        if group_id not in known_group_ids(db):
            _flash(request, "该群没有授权或分群配置记录", "error")
            return _redirect("/admin")
        access = access or SimpleNamespace(group_id=group_id, role="admin")
    elif access is None:
        _flash(request, "你没有该群的网页管理权限", "error")
        return _redirect("/user")
    elif access.role == "rcon" and not rcon:
        _flash(request, "该账号仅登记了本群的 RCON 授权。", "warning")
        return _redirect("/user")
    if require_active or (not user.is_admin and access.role == "rcon"):
        check_access = _rcon_edit_status if rcon else _group_edit_status
        editable, reason = check_access(group_id, db)
        if not editable:
            _flash(request, reason, "warning")
            if not require_active:
                return _redirect("/user")
            return _redirect(_group_path(user, group_id))
    return access


def _snapshot_and_log(
    request: Request,
    db: Session,
    user: User,
    group_id: str,
    action: str,
    summary: str,
    changes: dict | None = None,
) -> None:
    logged_changes = dict(changes) if isinstance(changes, dict) else {}
    if not remote_data_mode():
        config = group_config_module().get_group_config(group_id)
        upsert_snapshot(db, group_id, config, user.id)
    else:
        # Keep the ordinary operation audit entry tied to the exact remote
        # revision it created.  This makes a web save visible as a sync event
        # in the admin log without adding a second request or a new table.
        snapshot = remote_store.get_snapshot(db, group_id, with_config=False)
        if snapshot is not None:
            updated_at = getattr(snapshot, "updated_at", None)
            if isinstance(updated_at, datetime):
                updated_at = updated_at.isoformat(timespec="seconds")
            try:
                revision = max(0, int(getattr(snapshot, "revision", 0) or 0))
            except (TypeError, ValueError, OverflowError):
                revision = 0
            try:
                applied_revision = max(
                    0, int(getattr(snapshot, "applied_revision", 0) or 0)
                )
            except (TypeError, ValueError, OverflowError):
                applied_revision = 0
            logged_changes["_sync"] = {
                "status": str(getattr(snapshot, "sync_status", "pending") or "pending"),
                "revision": revision,
                "applied_revision": applied_revision,
                "saved_at": str(updated_at or ""),
                "state": "pending",
            }
    add_audit_log(db, user, group_id, action, summary, request, logged_changes)
    db.commit()


def _request_group_page_refresh_once(
    request: Request,
    db: Session,
    user: User,
    group_id: str,
) -> bool:
    """Compatibility no-op for pre-1.10.82 callers.

    Opening a page must be read-only.  Older releases queued a Windows
    refresh here, which made ordinary browser reloads look like repeated
    configuration pulls in the local CMD.  A refresh is now queued only by
    the explicit ``/sync-refresh`` action for the selected group.
    """
    del request, db, user, group_id
    return False


def _clean_feedback_text(
    value: object,
    *,
    label: str,
    maximum: int,
    required: bool = True,
    single_line: bool = False,
) -> str:
    """Validate user-provided support text without leaking it into logs."""

    result = str(value or "").strip()
    if required and not result:
        raise PortalError(f"请填写{label}")
    if len(result) > maximum:
        raise PortalError(f"{label}不能超过 {maximum} 个字符")
    if "\x00" in result or (single_line and ("\r" in result or "\n" in result)):
        raise PortalError(f"{label}格式不正确")
    return result


def _global_blacklist_admin_view(db: Session) -> dict:
    """Build the administrator's canonical global-blacklist view."""

    groups = list_admin_groups(db)
    group_ids = [str(item.get("group_id", "")).strip() for item in groups]
    entries_by_id: dict[str, dict] = {}
    observed_runtime = False

    def add_entry(raw: object, source_group: str = "") -> None:
        if not isinstance(raw, dict):
            return
        user_id = str(raw.get("user_id", "") or "").strip()
        if not user_id.isdigit() or not 5 <= len(user_id) <= 20:
            return
        try:
            added_at = max(0, int(raw.get("added_at", raw.get("created_at", 0)) or 0))
        except (TypeError, ValueError, OverflowError):
            added_at = 0
        try:
            expire_time = max(0, int(raw.get("expire_time", 0) or 0))
        except (TypeError, ValueError, OverflowError):
            expire_time = 0
        active = bool(raw.get("active", raw.get("is_active", True)))
        if expire_time and expire_time <= int(unix_time()):
            active = False
        allowed_groups = raw.get("allowed_groups", [])
        allowed_groups = sorted(
            {
                str(item).strip()[:32]
                for item in allowed_groups
                if str(item).strip()
            }
        ) if isinstance(allowed_groups, list) else []
        current = entries_by_id.get(user_id)
        if current is None:
            current = {
                "user_id": user_id,
                "user_name": str(raw.get("user_name", "") or "")[:80],
                "active": active,
                "ban_type": str(raw.get("ban_type", "") or "")[:24],
                "reason": str(raw.get("reason", "") or "")[:240],
                "operator_id": str(raw.get("operator_id", raw.get("added_by", "")) or "")[:32],
                "added_at": added_at,
                "expire_time": expire_time,
                "allowed_groups": allowed_groups,
                "source_groups": [],
            }
            entries_by_id[user_id] = current
        else:
            current["active"] = bool(current.get("active")) or active
            current["allowed_groups"] = sorted(
                set(current.get("allowed_groups", [])) | set(allowed_groups)
            )[:500]
            if added_at > int(current.get("added_at", 0) or 0):
                for key in ("user_name", "ban_type", "reason", "operator_id", "added_at", "expire_time"):
                    if key in raw:
                        current[key] = (
                            str(raw.get(key, "") or "")[:240]
                            if key in {"reason", "ban_type", "operator_id", "user_name"}
                            else added_at if key == "added_at" else expire_time if key == "expire_time" else current[key]
                        )
        if source_group and source_group not in current["source_groups"]:
            current["source_groups"].append(source_group)

    if remote_data_mode():
        snapshots = remote_store.list_snapshots(db, group_ids)
        for group_id, snapshot in snapshots.items():
            raw_runtime = getattr(snapshot, "runtime_json", None)
            if isinstance(raw_runtime, (str, bytes, bytearray)):
                try:
                    raw_runtime = json.loads(raw_runtime)
                except (TypeError, ValueError, json.JSONDecodeError):
                    raw_runtime = {}
            if not isinstance(raw_runtime, dict):
                continue
            panel = raw_runtime.get("global_blacklist_admin")
            if not isinstance(panel, dict):
                panel = raw_runtime.get("global_blacklist")
            if isinstance(panel, dict):
                observed_runtime = True
            rows = panel.get("entries", []) if isinstance(panel, dict) else []
            for row in rows if isinstance(rows, list) else []:
                add_entry(row, str(group_id))
    else:
        try:
            from ..qqadmin.blacklist import load_global_blacklist

            records = load_global_blacklist()
            for user_id, record in (records.items() if isinstance(records, dict) else []):
                add_entry({"user_id": user_id, **record} if isinstance(record, dict) else {}, "")
        except Exception:
            logger.exception("Unable to load local global blacklist for admin page")

    entries = list(entries_by_id.values())
    for entry in entries:
        entry["added_at_text"] = (
            datetime.fromtimestamp(entry["added_at"]).strftime("%Y-%m-%d %H:%M")
            if entry.get("added_at") else "未知"
        )
        entry["expire_time_text"] = (
            datetime.fromtimestamp(entry["expire_time"]).strftime("%Y-%m-%d %H:%M")
            if entry.get("expire_time") else "长期"
        )
    entries.sort(key=lambda item: (not bool(item.get("active")), -int(item.get("added_at", 0) or 0)))
    active_entries = [item for item in entries if item.get("active")]
    permanent = sum(1 for item in active_entries if not item.get("expire_time"))
    return {
        "available": observed_runtime or not remote_data_mode(),
        "entries": entries[:500],
        "total": len(entries),
        "active": len(active_entries),
        "permanent": permanent,
        "temporary": max(0, len(active_entries) - permanent),
        "inactive": max(0, len(entries) - len(active_entries)),
        "groups": [
            {
                "group_id": item.get("group_id", ""),
                "label": item.get("group_display_name") or item.get("group_id", ""),
            }
            for item in groups
        ],
    }


def _queue_staged_update_after_response(update_id: str, operator_id: int) -> None:
    """Publish a staged portal update after its browser response was sent.

    Publishing ``*.request`` wakes a root-owned worker that can eventually
    restart this service. Scheduling it as a FastAPI background task gives
    Nginx the completed response first. The root watcher adds its own short
    grace period before it starts the installer, so a fast local update cannot
    tear down the upstream connection while the browser is still receiving
    that response.
    """

    try:
        queue_staged_update(update_id)
    except UpdateError:
        discard_staged_update(update_id)
        logger.exception("Unable to queue staged portal update update_id=%s", update_id)
        # A background task cannot change the already-sent flash message.
        # Record a bounded, secret-free failure in the same administrator audit
        # trail so the next page visit has an actionable server-side record.
        db = get_session_factory()()
        try:
            add_audit_log(
                db,
                db.get(User, operator_id),
                None,
                "portal_update_queue_failed",
                "网页更新包未能进入服务器更新队列，请检查网页服务日志和更新目录权限",
                changes={"update_id": update_id},
            )
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            logger.exception(
                "Unable to record portal update queue failure update_id=%s", update_id
            )
        finally:
            db.close()


def _deliver_feedback_notification(
    feedback_id: int, recipient: str, settings: Settings
) -> None:
    """Send a queued support email outside the browser request lifecycle.

    The submitted feedback row is committed before this task is scheduled.
    A separate session therefore makes SMTP latency and failures invisible to
    the customer form, while the resulting delivery state remains visible to
    administrators.
    """

    db = get_session_factory()()
    try:
        feedback = db.get(PortalFeedback, feedback_id)
        if feedback is None or feedback.email_state != "queued":
            return
        reporter = db.get(User, feedback.user_id)
        try:
            send_feedback_notification(
                db,
                settings,
                recipient,
                feedback_id=feedback.id,
                username=reporter.username if reporter is not None else f"用户 #{feedback.user_id}",
                group_id=feedback.group_id or "",
                category=FEEDBACK_CATEGORIES.get(feedback.category, feedback.category),
                subject=feedback.subject,
                content=feedback.content,
            )
        except (ValueError, PortalError) as exc:
            feedback.email_state = "failed"
            feedback.email_error = str(exc)[:255]
            logger.warning("Feedback email delivery failed feedback_id=%s", feedback_id)
        except Exception:
            feedback.email_state = "failed"
            feedback.email_error = "邮件发送发生未知错误，请检查服务日志"[:255]
            logger.exception("Feedback email delivery crashed feedback_id=%s", feedback_id)
        else:
            feedback.email_state = "sent"
            feedback.email_error = ""
        db.commit()
    except SQLAlchemyError:
        db.rollback()
        logger.exception("Unable to record feedback email state feedback_id=%s", feedback_id)
    finally:
        db.close()


MAX_SYNC_JSON_BYTES = 10_000_000


async def _read_sync_json(request: Request) -> Any:
    """Enforce the same limit for chunked uploads without a Content-Length."""
    body = bytearray()
    async for chunk in request.stream():
        if len(body) + len(chunk) > MAX_SYNC_JSON_BYTES:
            raise HTTPException(status_code=413, detail="请求内容过大")
        body.extend(chunk)
    return json.loads(body)


def _prune_history_batch(cursor: int) -> tuple[int | None, bool]:
    with get_session_factory().begin() as db:
        retention = get_console_settings(db)["retention"]
        removed = remote_store.prune_console_events(db, retention)
        next_cursor = remote_store.prune_expired_messages(db, cursor)
        return next_cursor, removed == remote_store.RETENTION_BATCH_SIZE


async def _maintain_history():
    cursor = 0
    while True:
        try:
            next_cursor, more_logs = await run_in_threadpool(
                _prune_history_batch, cursor
            )
            cursor = next_cursor or 0
            delay = 1 if next_cursor is not None or more_logs else 300
        except Exception:
            logger.exception("清理过期聊天记录和运行日志失败")
            delay = 300
        await asyncio.sleep(delay)


def create_app() -> FastAPI:
    settings = Settings.from_env()

    @asynccontextmanager
    async def lifespan(_app: FastAPI):
        init_database()
        # Load the optional database override once.  The admin save route
        # updates this in-memory value immediately; a restart reloads it from
        # the same portal-only setting without touching the Windows client.
        session_db = get_session_factory()()
        try:
            app.state.session_max_age = get_session_max_age(
                session_db, settings.session_max_age
            )
        finally:
            session_db.close()
        if settings.data_mode != "remote":
            yield
            return
        maintenance = asyncio.create_task(_maintain_history())
        try:
            yield
        finally:
            maintenance.cancel()
            await asyncio.gather(maintenance, return_exceptions=True)

    app = FastAPI(
        title=settings.portal_name,
        docs_url=None,
        redoc_url=None,
        lifespan=lifespan,
    )
    app.state.settings = settings
    app.state.session_max_age = settings.session_max_age
    # Keep one lock per group instead of one global queue. Ten unrelated groups
    # can sync in parallel, while writes for the same group remain ordered.
    app.state.sync_group_locks = WeakValueDictionary()
    app.state.sync_group_locks_guard = asyncio.Lock()
    app.state.sync_write_slots = asyncio.Semaphore(max(1, min(4, settings.database_pool_size // 2)))
    app.state.update_upload_lock = asyncio.Lock()
    # Admit expensive requests before parsing JSON or opening a history cursor.
    app.state.sync_read_slots = asyncio.Semaphore(4)
    app.state.history_read_slots = asyncio.Semaphore(2)
    app.state.image_read_slots = asyncio.Semaphore(4)
    app.state.dummy_password_hash = hash_password("dummy-password-for-timing-check")
    app.add_middleware(
        PortalSessionMiddleware,
        secret_key=settings.session_secret,
        # ``session_cookie`` is the safe fallback for routes without a role
        # prefix; the resolver selects the isolated admin/customer cookie for
        # normal requests.
        session_cookie=USER_SESSION_COOKIE,
        cookie_resolver=_session_cookie_for_scope,
        legacy_session_cookie=LEGACY_SESSION_COOKIE,
        max_age=settings.session_max_age,
        max_age_provider=lambda: getattr(
            app.state, "session_max_age", settings.session_max_age
        ),
        same_site="lax",
        https_only=settings.secure_cookies,
    )
    app.mount("/static", StaticFiles(directory=str(BASE_DIR / "static")), name="static")

    @app.middleware("http")
    async def security_headers(request: Request, call_next):
        started_at = perf_counter()
        request.state.request_id = uuid4().hex[:16]
        admin_path = settings.admin_path
        original_path = str(request.scope.get("path", "") or "")
        admin_redirect: RedirectResponse | None = None
        if admin_path != "/admin":
            if original_path == admin_path or original_path.startswith(admin_path + "/"):
                suffix = original_path[len(admin_path):]
                normalized_path = "/admin" + suffix
                request.scope["path"] = normalized_path
                request.scope["raw_path"] = normalized_path.encode("utf-8")
            elif original_path == "/admin" or original_path.startswith("/admin/"):
                suffix = original_path[len("/admin"):]
                admin_redirect = RedirectResponse(
                    f"{admin_path}{suffix}", status_code=307
                )
        try:
            content_length = int(request.headers.get("content-length", "0"))
        except ValueError:
            content_length = 0
        if request.url.path == "/admin/update" and request.method == "POST":
            # The archive itself is capped at 80 MiB; allow only a small,
            # fixed multipart envelope around it.  Nginx uses the same 82 MiB
            # request ceiling in the shipped reverse-proxy example.
            size_limit = MAX_UPDATE_REQUEST_BYTES
        elif request.method == "POST" and request.url.path.startswith("/api/sync/v1/database-snapshots/"):
            size_limit = 256 * 1024 * 1024
        elif (
            request.method == "POST"
            and request.url.path in {"/user/appearance", "/admin/appearance"}
        ):
            # Appearance uploads are deliberately the sole non-update form
            # route that may exceed 1 MiB. The total transport budget protects
            # the HTTP worker; each source image is then format/pixel checked
            # and re-encoded to a compact WebP before entering the database.
            size_limit = theme_service.MAX_THEME_REQUEST_BYTES
        elif (
            request.method == "POST"
            and request.url.path.endswith("/replies")
            and request.url.path.startswith(("/user/groups/", "/admin/groups/"))
        ):
            # Reply images are independently bounded and never enter sync
            # JSON.  Keep this larger multipart budget separate from normal
            # text forms so several selected images are accepted without
            # weakening the rest of the portal's request limit.
            size_limit = reply_asset_service.MAX_REPLY_REQUEST_BYTES
        else:
            size_limit = (
                MAX_SYNC_JSON_BYTES if request.url.path.startswith("/api/sync/") else 1_000_000
            )
        slots = None
        if request.method == "POST" and request.url.path.startswith("/api/sync/"):
            slots = app.state.sync_read_slots
        elif request.url.path.endswith("/messages"):
            slots = app.state.history_read_slots
        elif "/messages/media/" in request.url.path:
            slots = app.state.image_read_slots
        if admin_redirect is not None:
            response = admin_redirect
        elif content_length > size_limit:
            response = JSONResponse({"detail": "请求内容过大"}, status_code=413)
        elif request.url.path == "/admin/update" and request.method == "POST":
            if (
                app.state.update_upload_lock.locked()
                or get_update_status().get("state") in {"queued", "installing"}
            ):
                response = JSONResponse(
                    {"detail": "已有更新任务，请等待完成后再上传。"},
                    status_code=409,
                    headers={"Retry-After": "5"},
                )
            else:
                async with app.state.update_upload_lock:
                    response = await call_next(request)
        elif slots is not None:
            try:
                await asyncio.wait_for(slots.acquire(), timeout=2)
            except TimeoutError:
                response = JSONResponse(
                    {"detail": "服务器繁忙，请稍后重试", "code": "sync_storage_busy"},
                    status_code=503,
                    headers={"Retry-After": "5"},
                )
            else:
                try:
                    response = await call_next(request)
                finally:
                    slots.release()
        else:
            response = await call_next(request)
        location = response.headers.get("location", "")
        if (
            admin_path != "/admin"
            and (location == "/admin" or location.startswith("/admin/"))
        ):
            response.headers["location"] = f"{admin_path}{location[len('/admin'):]}"
        content_type = response.headers.get("content-type", "").lower()
        rewrite_admin = admin_path != "/admin" and content_type.startswith("text/html")
        # These short-lived, same-origin fragments repeat the same forms in every inventory row.
        # Compress after the custom admin path rewrite, before sending the HTML to the browser.
        gzip_inventory = (
            response.status_code == 200 and content_type.startswith("text/html")
            and "X-Gift-Inventory" in response.headers.get("vary", "")
            and "content-encoding" not in response.headers
            and _accepts_gzip(request.headers.get("accept-encoding", ""))
        )
        if rewrite_admin or gzip_inventory:
            body = b"".join([chunk async for chunk in response.body_iterator])
            if rewrite_admin:
                body = body.replace(b"/admin", admin_path.encode("utf-8"))
            if gzip_inventory and len(body) >= 2048:
                body = gzip.compress(body, compresslevel=3, mtime=0)
                response.headers["Content-Encoding"] = "gzip"
            rewritten = Response(content=body, status_code=response.status_code)
            rewritten.raw_headers = [
                (key, value)
                for key, value in response.raw_headers
                if key.lower() != b"content-length"
            ]
            rewritten.raw_headers.append(
                (b"content-length", str(len(body)).encode("ascii"))
            )
            rewritten.background = response.background
            response = rewritten
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Referrer-Policy"] = "same-origin"
        response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
        response.headers["Content-Security-Policy"] = (
            "default-src 'self'; style-src 'self'; script-src 'self'; "
            # QQ supplies signed short-lived media URLs through its own CDN.
            # Keep the allow-list narrow while permitting the browser to show
            # the already-authorized image and play the recorded voice/video.
            "img-src 'self' data: blob: https://*.qq.com https://*.qpic.cn "
            "https://*.gtimg.cn https://*.nt.qq.com.cn https://koishi.js.org; "
            "media-src 'self' https://*.qq.com https://*.qpic.cn "
            "https://*.gtimg.cn https://*.nt.qq.com.cn https://koishi.js.org; "
            "form-action 'self'; frame-ancestors 'none'"
        )
        elapsed_ms = max(0, round((perf_counter() - started_at) * 1000))
        response.headers["X-Response-Time-Ms"] = str(elapsed_ms)
        if elapsed_ms >= SLOW_REQUEST_LOG_MS:
            # Keep slow-refresh diagnosis on the server side; query strings
            # may contain user-entered names or filters and are not needed to
            # identify a route bottleneck.
            logger.warning(
                "Slow web request request_id=%s method=%s path=%s status=%s elapsed_ms=%s",
                getattr(request.state, "request_id", ""),
                request.method,
                request.url.path,
                response.status_code,
                elapsed_ms,
            )
        response.headers["X-Request-ID"] = request.state.request_id
        if request.url.path.startswith("/static/"):
            # CSS and tiny client-side interaction code are versioned in the
            # template URL.  Let the browser/EO cache them so page switches do
            # not repeatedly wait for the Linux origin.
            response.headers["Cache-Control"] = "public, max-age=604800, immutable"
        elif request.url.path.startswith(("/user", "/admin")) and not response.headers.get(
            "Cache-Control"
        ):
            # Group sync state is heartbeat-driven and changes independently
            # of the browser request. Authenticated HTML must not be served
            # from a browser/CDN cache after Windows has acknowledged a
            # refresh; otherwise the page can continue showing "等待连接"
            # even though the database is already current. Leave explicit
            # asset/update cache policies above untouched.
            response.headers["Cache-Control"] = "private, no-store"
        return response

    @app.exception_handler(PortalError)
    async def portal_error_handler(request: Request, exc: PortalError):
        if request.headers.get("accept", "").startswith("application/json"):
            return JSONResponse({"detail": str(exc)}, status_code=400)
        user = None
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context=_template_context(request, user, error=str(exc)),
            status_code=400,
        )

    @app.exception_handler(SyncAuthenticationError)
    async def sync_authentication_error_handler(
        _request: Request, _exc: SyncAuthenticationError
    ):
        # This endpoint is consumed by the Windows plugin, never by a browser
        # form.  A structured 401 makes a copied/mismatched token distinct from
        # malformed JSON, a 5xx response, or a transport timeout.
        return JSONResponse(
            {
                "detail": "同步令牌无效，请核对 Windows 插件与网页服务器的同步令牌。",
                "code": "sync_token_invalid",
            },
            status_code=401,
        )

    @app.exception_handler(SyncQueueBusy)
    async def sync_queue_busy_handler(_request: Request, _exc: SyncQueueBusy):
        return JSONResponse(
            {"detail": "网页同步排队繁忙，稍后重试。", "code": "sync_storage_busy"},
            status_code=503, headers={"Retry-After": "5"},
        )

    @app.exception_handler(SQLAlchemyError)
    async def database_error_handler(request: Request, _exc: SQLAlchemyError):
        # Database pool exhaustion and transient row locks should fail quickly
        # with an actionable response instead of leaving a browser waiting for
        # its proxy timeout.  Detailed exceptions stay in the server log.
        logger.warning(
            "Database request failed request_id=%s path=%s error=%s",
            getattr(request.state, "request_id", ""),
            request.url.path,
            type(_exc).__name__,
        )
        if request.url.path.startswith("/api/") or request.headers.get(
            "accept", ""
        ).startswith("application/json"):
            return JSONResponse(
                {"detail": "数据库暂时繁忙，请稍后重试同步。"}, status_code=503
            )
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context=_template_context(
                request,
                None,
                error="数据库暂时无法完成请求，请稍后刷新重试。",
            ),
            status_code=503,
        )

    @app.exception_handler(Exception)
    async def unexpected_error_handler(request: Request, exc: Exception):
        # Do not expose tracebacks or internal configuration to customers.  The
        # server log retains the traceback and the browser receives a usable
        # retry page instead of Starlette's blank "Internal Server Error".
        logger.exception(
            "Unhandled portal request failed request_id=%s path=%s",
            getattr(request.state, "request_id", ""),
            request.url.path,
        )
        if request.url.path.startswith("/api/") or request.headers.get(
            "accept", ""
        ).startswith("application/json"):
            return JSONResponse(
                {
                    "detail": "网页服务暂时无法处理请求，请稍后重试。",
                    "code": "internal_error",
                },
                status_code=500,
            )
        return templates.TemplateResponse(
            request=request,
            name="error.html",
            context=_template_context(
                request,
                None,
                error="群配置暂时无法加载。请刷新后重试；若问题持续，请联系管理员查看 joker-web 服务日志。",
            ),
            status_code=500,
        )

    @app.get("/health/live")
    def health_live():
        """Process-only check: use it to distinguish portal and MySQL faults."""
        return {"status": "ok"}

    @app.get("/health")
    @app.get("/health/ready")
    def health(db: Session = Depends(get_db)):
        # Do not use COUNT(*) here: this endpoint is polled by deployment and
        # monitoring tools and should be independent of table size.
        db.execute(select(1)).scalar_one()
        return {"status": "ok"}

    async def _run_serialized_sync_write(
        operation,
        *args,
        timeout: float | None = None,
        lock_keys: list[object] | tuple[object, ...] | set[object] | None = None,
    ):
        """Run one sync write while serializing only overlapping group scopes."""

        normalized_keys = sorted(
            {
                str(value or "").strip()[:80]
                for value in (lock_keys or [])
                if str(value or "").strip()
            }
        )
        if not normalized_keys:
            normalized_keys = ["__sync_global__"]
        async with app.state.sync_group_locks_guard:
            locks = [
                app.state.sync_group_locks.setdefault(key, asyncio.Lock())
                for key in normalized_keys
            ]

        acquired: list[asyncio.Lock] = []
        queue_deadline = asyncio.get_running_loop().time() + 5.0
        slot_acquired = False

        def defer_lock_release(task: asyncio.Task) -> None:
            nonlocal slot_acquired
            held_locks = tuple(acquired)
            acquired.clear()
            release_slot = slot_acquired
            slot_acquired = False

            async def release_after_completion() -> None:
                try:
                    await task
                except Exception:
                    logger.debug("后台网页同步事务已结束", exc_info=True)
                finally:
                    for lock in reversed(held_locks):
                        if lock.locked():
                            lock.release()
                    if release_slot:
                        app.state.sync_write_slots.release()

            asyncio.create_task(release_after_completion())

        try:
            # All keys are sorted before acquisition, preventing deadlocks when
            # two multi-group exchanges overlap on only part of their scopes.
            for lock in locks:
                remaining = queue_deadline - asyncio.get_running_loop().time()
                if remaining <= 0:
                    raise SyncQueueBusy
                try:
                    await asyncio.wait_for(lock.acquire(), timeout=remaining)
                except asyncio.TimeoutError as exc:
                    raise SyncQueueBusy from exc
                acquired.append(lock)
            remaining = queue_deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise SyncQueueBusy
            try:
                await asyncio.wait_for(app.state.sync_write_slots.acquire(), timeout=remaining)
            except asyncio.TimeoutError as exc:
                raise SyncQueueBusy from exc
            slot_acquired = True
            task = asyncio.create_task(run_in_threadpool(operation, *args))
            if timeout is None:
                try:
                    return await asyncio.shield(task)
                except asyncio.CancelledError:
                    defer_lock_release(task)
                    raise
            try:
                # A worker thread cannot be interrupted halfway through a
                # transaction. Keep the group locks until it commits/rolls back.
                return await asyncio.wait_for(asyncio.shield(task), timeout=timeout)
            except asyncio.TimeoutError:
                defer_lock_release(task)
                raise
            except asyncio.CancelledError:
                defer_lock_release(task)
                raise
        finally:
            for lock in reversed(acquired):
                if lock.locked():
                    lock.release()
            if slot_acquired:
                app.state.sync_write_slots.release()

    def _require_sync_token(request: Request) -> None:
        supplied = request.headers.get("authorization", "")
        configured_token = str(settings.sync_token or "").strip()
        expected = f"Bearer {configured_token}"
        if not configured_token or not hmac.compare_digest(supplied, expected):
            raise SyncAuthenticationError("sync token invalid")

    def _card_pepper_mismatch_response(request: Request) -> JSONResponse | None:
        """Fail closed when Windows and portal use different card salts.

        The sync bearer token authenticates the request, but it cannot tell us
        whether both sides create the same card fingerprint.  Without this
        handshake, normal-looking configuration sync can silently leave every
        card claim in the misleading "not yet synchronized" state.
        """
        supplied = request.headers.get("x-joker-card-pepper-proof", "")
        expected = card_pepper_proof(settings.card_pepper)
        if supplied and hmac.compare_digest(supplied, expected):
            return None
        return JSONResponse(
            {
                "detail": "Windows 插件的 Card Pepper 与网页服务器不一致，请核对同步配置。",
                "code": "card_pepper_mismatch",
            },
            status_code=409,
        )


    @app.get("/api/sync/v1/reply-assets/{asset_id}")
    def sync_reply_asset(asset_id: int, request: Request, db: Session = Depends(get_db)):
        """Return one reply image to its linked Windows sync client only.

        The browser never receives this endpoint from a group configuration.
        It uses the same bearer token, Card Pepper proof and stable Windows
        client identity as a normal exchange, then verifies that the asset is
        still referenced by a group assigned to that client.
        """

        _require_sync_token(request)
        if settings.data_mode != "remote":
            return Response(status_code=404)
        pepper_mismatch = _card_pepper_mismatch_response(request)
        if pepper_mismatch is not None:
            return pepper_mismatch
        client_id, client_id_error = _extract_sync_client_id(request)
        if client_id_error is not None:
            # Keep malformed asset requests indistinguishable from a missing
            # asset to avoid turning this authenticated endpoint into an
            # asset-id oracle.  Exchange/ACK return the structured 400 below.
            return Response(status_code=404)
        asset = reply_asset_service.find_reply_asset(db, asset_id)
        if not client_id or asset is None:
            return Response(status_code=404)
        snapshot = remote_store.get_snapshot(db, asset.group_id)
        if (
            snapshot is None
            or not snapshot.client_id
            or not hmac.compare_digest(str(snapshot.client_id), client_id)
        ):
            return Response(status_code=404)
        referenced = reply_asset_service.get_referenced_reply_asset(
            db, asset.group_id, asset.id, snapshot.config_json
        )
        if referenced is None:
            return Response(status_code=404)
        return Response(
            content=referenced.image_data,
            media_type=referenced.content_type,
            headers={
                "Cache-Control": "private, no-store",
                "ETag": f'"{referenced.sha256}"',
                "X-Content-Type-Options": "nosniff",
            },
        )







    @app.get("/user/groups/{group_id}/reply-assets/{asset_id}")
    @app.get("/admin/groups/{group_id}/reply-assets/{asset_id}")
    def portal_reply_asset(
        group_id: str,
        asset_id: int,
        request: Request,
        db: Session = Depends(get_db),
    ):
        """Serve a saved automatic-reply image to an authorized group user.

        Reply assets are private database records, unlike shared appearance
        images.  Require the normal group access check and verify that the
        exact asset is still referenced by the current projection before
        returning bytes.  This gives the Linux UI a useful preview without
        exposing an unrestricted asset-ID endpoint.
        """

        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id)
        if isinstance(access, RedirectResponse):
            return access
        if settings.data_mode != "remote":
            return Response(status_code=404)
        try:
            config = remote_store.get_config(db, group_id)
            asset = reply_asset_service.get_referenced_reply_asset(
                db, group_id, asset_id, config
            )
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to load portal reply asset group_id=%s asset_id=%s request_id=%s",
                group_id,
                asset_id,
                getattr(request.state, "request_id", ""),
            )
            return Response(status_code=404)
        if asset is None:
            return Response(status_code=404)
        etag = f'"{asset.sha256}"'
        if request.headers.get("if-none-match", "").strip() == etag:
            return Response(
                status_code=304,
                headers={
                    "Cache-Control": "private, no-cache",
                    "ETag": etag,
                    "Vary": "Cookie",
                },
            )
        return Response(
            content=bytes(asset.image_data),
            media_type=asset.content_type,
            headers={
                "Cache-Control": "private, no-cache",
                "ETag": etag,
                "Vary": "Cookie",
                "X-Content-Type-Options": "nosniff",
            },
        )

    @app.post("/api/sync/v1/config-pull")
    async def sync_config_pull(request: Request):
        _require_sync_token(request)
        if settings.data_mode != "remote":
            return JSONResponse(
                {"status": "error", "code": "remote_mode_disabled"},
                status_code=409,
            )
        pepper_mismatch = _card_pepper_mismatch_response(request)
        if pepper_mismatch is not None:
            return pepper_mismatch
        try:
            payload = await _read_sync_json(request)
        except (UnicodeDecodeError, ValueError):
            return JSONResponse(
                {"status": "error", "code": "invalid_pull_target"},
                status_code=400,
            )
        if not isinstance(payload, dict):
            return JSONResponse(
                {"status": "error", "code": "invalid_pull_target"},
                status_code=400,
            )
        client_id, client_id_error = _extract_sync_client_id(request, payload)
        if client_id_error is not None:
            return client_id_error
        group_id = str(payload.get("group_id", "") or "").strip()
        if not remote_store.GROUP_ID_RE.fullmatch(group_id):
            return JSONResponse(
                {"status": "error", "code": "invalid_pull_target"},
                status_code=400,
            )
        try:
            return await _run_serialized_sync_write(
                _process_group_config_pull_request,
                group_id,
                client_id,
                lock_keys=[group_id],
            )
        except Exception:
            logger.exception(
                "Windows 手动拉取群配置请求入队失败 client=%s group=%s",
                client_id,
                group_id,
            )
            return JSONResponse(
                {"status": "error", "code": "sync_storage_busy"},
                status_code=503,
                headers={"Retry-After": "5"},
            )

    @app.post("/api/sync/v1/heartbeat")
    async def sync_heartbeat(request: Request, background_tasks: BackgroundTasks):
        """Refresh Windows liveness without waiting for a full exchange."""
        _require_sync_token(request)
        if settings.data_mode != "remote":
            return JSONResponse(
                {"status": "error", "code": "remote_mode_disabled"},
                status_code=409,
            )
        pepper_mismatch = _card_pepper_mismatch_response(request)
        if pepper_mismatch is not None:
            return pepper_mismatch
        try:
            payload = await _read_sync_json(request)
        except (UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "心跳数据格式无效"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "心跳数据格式无效"}, status_code=400)
        client_id, client_id_error = _extract_sync_client_id(request, payload)
        if client_id_error is not None:
            return client_id_error
        game_auth = payload.get("game_auth", [])
        if not isinstance(game_auth, list) or len(game_auth) > 5000:
            return JSONResponse({"detail": "游戏心跳数据格式无效"}, status_code=400)
        game_auth_source_complete = payload.get("game_auth_source_complete", False)
        if not isinstance(game_auth_source_complete, bool):
            return JSONResponse({"detail": "授权来源状态格式无效"}, status_code=400)
        try:
            result = await run_in_threadpool(_process_sync_heartbeat, client_id)
            if result.get("status") == "ok" and not result.get("blocked"):
                background_tasks.add_task(
                    _process_sync_heartbeat_details,
                    client_id,
                    game_auth,
                    game_auth_source_complete,
                )
            return result
        except Exception:
            logger.exception("Windows 轻量心跳处理失败 client=%s", client_id)
            return JSONResponse(
                {"detail": "Windows 心跳暂时无法写入", "code": "sync_storage_busy"},
                status_code=503,
                headers={"Retry-After": "5"},
            )

    @app.post("/api/sync/v1/exchange")
    async def sync_exchange(
        request: Request, background_tasks: BackgroundTasks
    ):
        _require_sync_token(request)
        if settings.data_mode != "remote":
            return JSONResponse(
                {
                    "detail": "网页未启用远程同步模式",
                    "code": "remote_mode_disabled",
                },
                status_code=409,
            )
        pepper_mismatch = _card_pepper_mismatch_response(request)
        if pepper_mismatch is not None:
            return pepper_mismatch
        try:
            payload = await _read_sync_json(request)
        except (UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "同步数据格式无效"}, status_code=400)
        # The JSON decoder accepts any JSON value.  Reject arrays/scalars
        # before accessing optional fields below so a malformed but otherwise
        # authenticated request returns a useful 400 instead of a server 500.
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "同步数据格式无效"}, status_code=400)
        groups = payload.get("groups", [])
        if not isinstance(groups, list) or len(groups) > 5000:
            return JSONResponse({"detail": "同步数据格式无效"}, status_code=400)
        console_events = payload.get("console_events", [])
        if not isinstance(console_events, list) or len(console_events) > 500:
            return JSONResponse({"detail": "运行日志格式无效"}, status_code=400)
        apply_failures = payload.get("apply_failures", [])
        if not isinstance(apply_failures, list) or len(apply_failures) > 5000:
            return JSONResponse({"detail": "同步失败回执格式无效"}, status_code=400)
        runtime_summaries = payload.get("runtime_summaries", {})
        if not isinstance(runtime_summaries, dict) or len(runtime_summaries) > 5000:
            return JSONResponse({"detail": "运行摘要格式无效"}, status_code=400)
        client_id, client_id_error = _extract_sync_client_id(request, payload)
        if client_id_error is not None:
            return client_id_error
        known_group_ids = payload.get("known_group_ids", [])
        if not isinstance(known_group_ids, list) or len(known_group_ids) > 5000:
            return JSONResponse({"detail": "群列表格式无效"}, status_code=400)
        local_group_ids = payload.get("local_group_ids", [])
        if not isinstance(local_group_ids, list) or len(local_group_ids) > 5000:
            return JSONResponse({"detail": "本机群列表格式无效"}, status_code=400)
        authoritative_group_ids = payload.get("authoritative_group_ids") is True
        has_config_source_flag = "config_source_complete" in payload
        has_auth_source_flag = "auth_source_complete" in payload
        if has_config_source_flag != has_auth_source_flag:
            return JSONResponse({"detail": "同步来源状态格式无效"}, status_code=400)
        if has_config_source_flag:
            config_source_complete = payload.get("config_source_complete")
            auth_source_complete = payload.get("auth_source_complete")
            if not isinstance(config_source_complete, bool) or not isinstance(
                auth_source_complete, bool
            ):
                return JSONResponse({"detail": "同步来源状态格式无效"}, status_code=400)
        else:
            # Compatibility with older Windows plugin releases that did not
            # send source-health fields.  A non-empty known inventory is
            # enough to accept that client's ordinary projection, but deletion
            # remains disabled because the old client cannot prove that its
            # local files were read completely.  An empty legacy envelope is
            # still treated as a protected heartbeat.
            legacy_has_inventory = bool(groups or known_group_ids)
            config_source_complete = bool(authoritative_group_ids or legacy_has_inventory)
            auth_source_complete = bool(authoritative_group_ids or legacy_has_inventory)
        game_auth_source_complete = payload.get("game_auth_source_complete")
        if game_auth_source_complete is None:
            game_auth_source_complete = bool(groups or known_group_ids or authoritative_group_ids)
        if not isinstance(game_auth_source_complete, bool):
            return JSONResponse({"detail": "游戏授权来源状态格式无效"}, status_code=400)
        sync_scope_complete = payload.get("sync_scope_complete", False)
        if not isinstance(sync_scope_complete, bool):
            return JSONResponse({"detail": "同步范围状态格式无效"}, status_code=400)
        # The Windows process reports only errors that happened *after* a
        # previous exchange succeeded (local JSON write or ACK).  Keep the
        # exact-revision guard in remote_store so an old report cannot turn a
        # newly saved configuration into an error state.  The whole
        # synchronous transaction runs in a worker thread so MySQL locks and
        # large projections do not block unrelated browser requests.
        # The exchange transaction updates several related rows (client
        # liveness, group cursors and configuration state). After the payload
        # reads were made lightweight, a short global write gate is safer than
        # letting different Windows clients acquire those rows in conflicting
        # orders. Browser requests never use this gate.
        exchange_lock_keys = {"__execution_exchange__"}

        try:
            result = await _run_serialized_sync_write(
                _process_sync_exchange,
                client_id,
                groups,
                known_group_ids,
                console_events,
                apply_failures,
                authoritative_group_ids,
                runtime_summaries,
                config_source_complete,
                auth_source_complete,
                sync_scope_complete,
                settings,
                game_auth_source_complete,
                _public_request_origin(request),
                local_group_ids,
                timeout=settings.sync_exchange_timeout_seconds,
                lock_keys=exchange_lock_keys,
            )
            return result
        except SyncQueueBusy:
            raise
        except asyncio.TimeoutError:
            logger.warning(
                "Windows 同步事务超时 client=%s timeout=%ss",
                client_id,
                settings.sync_exchange_timeout_seconds,
            )
            return JSONResponse(
                {
                    "detail": "网页同步繁忙，本次未完成；Windows 将保留本地数据并自动重试。",
                    "code": "sync_timeout",
                },
                status_code=503,
                headers={"Retry-After": "5"},
            )
        except Exception as exc:
            # A large/legacy runtime projection must never prevent the
            # configuration and heartbeat exchange from completing. Retry the
            # same transaction without read-only runtime panels; the member
            # directory is uploaded through its dedicated endpoint and will
            # be retried independently.
            if runtime_summaries:
                try:
                    fallback = await _run_serialized_sync_write(
                        _process_sync_exchange,
                        client_id,
                        groups,
                        known_group_ids,
                        console_events,
                        apply_failures,
                        authoritative_group_ids,
                        {},
                        config_source_complete,
                        auth_source_complete,
                        sync_scope_complete,
                        settings,
                        game_auth_source_complete,
                        _public_request_origin(request),
                        local_group_ids,
                        timeout=settings.sync_exchange_timeout_seconds,
                        lock_keys=exchange_lock_keys,
                    )
                    if isinstance(fallback, dict):
                        fallback["runtime_deferred"] = True
                        return fallback
                except Exception:
                    logger.exception(
                        "Windows 同步事务在跳过运行数据后仍失败 client=%s",
                        client_id,
                    )
            # Never turn a transient portal database lock or a malformed
            # runtime projection into an opaque reverse-proxy 500. Windows
            # can then retain its local cache and retry the exact envelope.
            retryable = _is_retryable_sync_storage_error(exc)
            logger.exception(
                "Windows 同步事务失败 client=%s retryable=%s",
                client_id,
                retryable,
            )
            return JSONResponse(
                {
                    "detail": (
                        "网页数据库正在处理其他同步，请稍后自动重试。"
                        if retryable
                        else "网页同步事务失败，请查看网页服务日志。"
                    ),
                    "code": "sync_storage_busy" if retryable else "sync_transaction_failed",
                },
                status_code=503,
            )

    @app.post("/api/sync/v1/ack")
    async def sync_ack(request: Request):
        _require_sync_token(request)
        if settings.data_mode != "remote":
            return JSONResponse(
                {
                    "detail": "网页未启用远程同步模式",
                    "code": "remote_mode_disabled",
                },
                status_code=409,
            )
        pepper_mismatch = _card_pepper_mismatch_response(request)
        if pepper_mismatch is not None:
            return pepper_mismatch
        try:
            payload = await _read_sync_json(request)
        except (UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "同步数据格式无效"}, status_code=400)
        # See exchange above: JSON arrays and scalar values are not valid sync
        # envelopes and must not reach ``payload.get``.
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "同步数据格式无效"}, status_code=400)
        groups = payload.get("groups", [])
        if not isinstance(groups, list) or len(groups) > 5000:
            return JSONResponse({"detail": "同步数据格式无效"}, status_code=400)
        client_id, client_id_error = _extract_sync_client_id(request, payload)
        if client_id_error is not None:
            return client_id_error
        return await _run_serialized_sync_write(
            _process_sync_ack,
            client_id,
            groups,
            lock_keys=[
                item.get("group_id")
                for item in groups
                if isinstance(item, dict)
            ],
        )

    @app.post("/api/sync/v1/member-directory")
    async def sync_member_directory(request: Request):
        """Receive a refreshed QQ member directory independently of heartbeat."""

        _require_sync_token(request)
        if settings.data_mode != "remote":
            return JSONResponse(
                {"detail": "网页未启用远程同步模式", "code": "remote_mode_disabled"},
                status_code=409,
            )
        pepper_mismatch = _card_pepper_mismatch_response(request)
        if pepper_mismatch is not None:
            return pepper_mismatch
        try:
            payload = await _read_sync_json(request)
        except (UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "成员目录格式无效"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "成员目录格式无效"}, status_code=400)
        scope_type = str(payload.get("scope_type", "group") or "group").strip().lower()
        group_id = str(payload.get("group_id", "")).strip()
        scope_id = str(payload.get("scope_id", "")).strip()
        if scope_type == "private":
            if not re.fullmatch(r"\d{5,20}", scope_id):
                return JSONResponse({"detail": "私聊对象格式无效"}, status_code=400)
            group_id = ""
        else:
            try:
                group_id = validate_group_id(group_id)
            except ValueError:
                return JSONResponse({"detail": "群号格式无效"}, status_code=400)
        members = payload.get("members", [])
        if not isinstance(members, list) or len(members) > 10000:
            return JSONResponse({"detail": "成员目录格式无效"}, status_code=400)
        members = [item for item in members if isinstance(item, dict)]
        client_id, client_id_error = _extract_sync_client_id(request, payload)
        if client_id_error is not None:
            return client_id_error
        if scope_type != "private" and not await run_in_threadpool(
            _portal_group_upload_allowed, group_id
        ):
            return JSONResponse(
                {
                    "detail": "该群尚未绑定当前 Windows 执行端",
                    "code": "group_client_not_bound",
                    "status": "rejected",
                    "stored_count": 0,
                },
                status_code=409,
            )
        levels_pending = bool(payload.get("levels_pending", False))
        snapshot_complete = bool(payload.get("snapshot_complete", True))
        try:
            expected_count = max(0, min(10000, int(payload.get("expected_count", 0) or 0)))
        except (TypeError, ValueError, OverflowError):
            expected_count = 0
        result = await _run_serialized_sync_write(
            _process_member_directory_upload,
            client_id,
            group_id,
            members,
            levels_pending,
            snapshot_complete,
            expected_count,
            lock_keys=[group_id or f"private:{scope_id}"],
        )
        stored_count = (
            int(result.get("stored_count", 0) or 0)
            if isinstance(result, dict)
            else 0
        )
        if isinstance(result, dict) and result.get("status") == "ok":
            logger.info(
                "Linux 已成功接收 Windows 群成员数据 group=%s received=%s stored=%s complete=%s expected=%s",
                group_id or scope_id,
                len(members),
                stored_count,
                snapshot_complete,
                expected_count,
            )
        elif isinstance(result, dict) and result.get("status") == "rejected":
            logger.debug(
                "Linux 未保存 Windows 群成员数据 group=%s code=%s received=%s",
                group_id or scope_id,
                result.get("code", "group_client_not_bound"),
                len(members),
            )
        else:
            logger.warning(
                "Linux 保存 Windows 群成员数据失败 group=%s code=%s received=%s",
                group_id or scope_id,
                result.get("code", "member_directory_storage_failed")
                if isinstance(result, dict)
                else "invalid_result",
                len(members),
            )
        if result.get("status") == "error":
            return JSONResponse(
                {
                    "detail": "网页数据库正在处理其他同步，成员列表已保留在 Windows，稍后自动重试。",
                    **result,
                },
                status_code=503,
            )
        if result.get("status") != "ok":
            return JSONResponse(
                {"detail": "该群尚未绑定当前 Windows 执行端", **result},
                status_code=409,
            )
        return result

    @app.post("/api/sync/v1/message-cache")
    async def sync_message_cache(request: Request):
        """Receive newly written Windows group-message summaries immediately."""

        _require_sync_token(request)
        if settings.data_mode != "remote":
            return JSONResponse(
                {"detail": "网页未启用远程同步模式", "code": "remote_mode_disabled"},
                status_code=409,
            )
        pepper_mismatch = _card_pepper_mismatch_response(request)
        if pepper_mismatch is not None:
            return pepper_mismatch
        try:
            payload = await _read_sync_json(request)
        except (UnicodeDecodeError, ValueError):
            return JSONResponse({"detail": "消息缓存格式无效"}, status_code=400)
        if not isinstance(payload, dict):
            return JSONResponse({"detail": "消息缓存格式无效"}, status_code=400)
        scope_type = str(payload.get("scope_type", "group") or "group").strip().lower()
        group_id = str(payload.get("group_id", "")).strip()
        scope_id = str(payload.get("scope_id", "")).strip()
        if scope_type == "private":
            if not re.fullmatch(r"\d{5,20}", scope_id):
                return JSONResponse({"detail": "私聊对象格式无效"}, status_code=400)
            group_id = ""
        else:
            try:
                group_id = validate_group_id(group_id)
            except ValueError:
                return JSONResponse({"detail": "群号格式无效"}, status_code=400)
        messages = payload.get("messages", [])
        if not isinstance(messages, list) or len(messages) > 100:
            return JSONResponse({"detail": "消息缓存格式无效"}, status_code=400)
        messages = [item for item in messages if isinstance(item, dict)]
        complete_user_id = str(payload.get("complete_user_id", "") or "").strip()
        if complete_user_id and not re.fullmatch(r"\d{5,20}", complete_user_id):
            return JSONResponse({"detail": "成员 QQ 号格式无效"}, status_code=400)
        try:
            complete_count = max(0, min(5000, int(payload.get("complete_count", 0) or 0)))
        except (TypeError, ValueError, OverflowError):
            complete_count = 0
        client_id, client_id_error = _extract_sync_client_id(request, payload)
        if client_id_error is not None:
            return client_id_error
        if scope_type != "private" and not await run_in_threadpool(
            _portal_group_upload_allowed, group_id
        ):
            return JSONResponse(
                {
                    "detail": "该群尚未绑定当前 Windows 执行端",
                    "code": "group_client_not_bound",
                    "status": "rejected",
                    "stored_count": 0,
                },
                status_code=409,
            )
        result = await _run_serialized_sync_write(
            _process_message_cache_upload,
            client_id,
            group_id,
            messages,
            scope_type,
            scope_id,
            complete_user_id,
            complete_count,
            lock_keys=[f"message-cache:{group_id or f'private:{scope_id}'}"],
        )
        if result.get("status") == "error":
            return JSONResponse(
                {
                    "detail": "网页消息缓存正在处理其他同步，Windows 会在下一次心跳重试。",
                    **result,
                },
                status_code=503,
            )
        if result.get("status") != "ok":
            return JSONResponse(
                {"detail": "该群尚未绑定当前 Windows 执行端", **result},
                status_code=409,
            )
        return result

    @app.get("/api/runner/v1/capabilities")
    def runner_capabilities(request: Request, db: Session = Depends(get_db)):
        """Authenticated discovery endpoint reserved for a future Linux runner."""
        _require_sync_token(request)
        if settings.data_mode != "remote":
            return JSONResponse(
                {
                    "detail": "网页未启用远程同步模式",
                    "code": "remote_mode_disabled",
                },
                status_code=409,
            )
        return get_runner_deployment(db)

    @app.get("/", include_in_schema=False)
    def index(request: Request, db: Session = Depends(get_db)):
        return _redirect(_role_home(_current_user(request, db)))

    @app.get("/login", include_in_schema=False)
    def legacy_login(request: Request, db: Session = Depends(get_db)):
        """Compatibility bookmark: the actual login pages are role-specific."""
        return _redirect(_role_home(_current_user(request, db)))

    @app.get("/admin/login", response_class=HTMLResponse)
    @app.get("/user/login", response_class=HTMLResponse)
    def login_page(request: Request, db: Session = Depends(get_db)):
        if request.url.path == "/login":
            return _redirect("/user/login")
        current = _current_user(request, db)
        if current:
            return _redirect(_role_home(current))
        prefix = _auth_prefix(request)
        return templates.TemplateResponse(
            request=request,
            name="admin_login.html" if prefix == "/admin" else "login.html",
            context=_template_context(request, auth_prefix=prefix),
        )

    @app.post("/admin/login")
    @app.post("/user/login")
    async def login(request: Request, db: Session = Depends(get_db)):
        if request.url.path == "/login":
            return _redirect("/user/login")
        prefix = _auth_prefix(request)
        form = await _validated_form(request)
        username = normalize_username(str(form.get("username", "")))
        password = str(form.get("password", ""))
        login_card = str(form.get("license_key", "") or "").strip()
        ip_address = request.client.host if request.client else ""
        cutoff = utcnow() - timedelta(minutes=15)
        db.execute(
            delete(LoginAttempt).where(
                LoginAttempt.created_at < utcnow() - timedelta(days=30)
            )
        )
        identity_failed_count = db.scalar(
            select(func.count())
            .select_from(LoginAttempt)
            .where(
                LoginAttempt.ip_address == ip_address,
                LoginAttempt.identity == username[:128],
                LoginAttempt.successful.is_(False),
                LoginAttempt.created_at >= cutoff,
            )
        ) or 0
        ip_failed_count = db.scalar(
            select(func.count())
            .select_from(LoginAttempt)
            .where(
                LoginAttempt.ip_address == ip_address,
                LoginAttempt.successful.is_(False),
                LoginAttempt.created_at >= cutoff,
            )
        ) or 0
        if identity_failed_count >= 10 or ip_failed_count >= 50:
            db.rollback()
            _flash(request, "登录失败次数过多，请 15 分钟后重试", "error")
            return _redirect(f"{prefix}/login")

        user = db.scalar(select(User).where(User.username == username))
        candidate_hash = (
            user.password_hash if user is not None else request.app.state.dummy_password_hash
        )
        password_matches = verify_password(password, candidate_hash)
        credentials_valid = bool(user and user.is_active and password_matches)
        requested_admin = prefix == "/admin"
        claimed_access = None
        if credentials_valid and user and not requested_admin and not user.is_admin and login_card:
            try:
                claimed_access = claim_activated_card(db, user, login_card, settings)
                add_audit_log(
                    db,
                    user,
                    claimed_access.group_id,
                    "license_claim",
                    "登录时登记群聊已激活卡密",
                    request,
                )
                db.flush()
            except (ValueError, PortalError, IntegrityError) as exc:
                db.rollback()
                _flash(request, str(exc) or "卡密登记失败，请检查卡密是否有效", "error")
                return _redirect(f"{prefix}/login")
        entitlement_valid = bool(
            credentials_valid
            and user
            and (user.is_admin or user_has_login_entitlement(db, user))
        )
        role_matches = bool(
            credentials_valid and user and bool(user.is_admin) == requested_admin
        )
        if credentials_valid and entitlement_valid and not role_matches:
            # Do not create a login session, audit entry, refresh request, or
            # successful LoginAttempt for a credential entered in the wrong
            # portal.  The two areas deliberately authenticate independently.
            db.rollback()
            target = "/admin/login" if user and user.is_admin else "/user/login"
            _flash(
                request,
                "该账号不属于当前入口，请使用对应的登录入口",
                "error",
            )
            return _redirect(target)
        success = credentials_valid and entitlement_valid and role_matches
        db.add(
            LoginAttempt(
                identity=username[:128], ip_address=ip_address[:64], successful=success
            )
        )
        if not success:
            db.commit()
            if credentials_valid and not entitlement_valid:
                _flash(
                    request,
                    "账号绑定的群聊卡密已删除或授权已撤销，暂时不能登录。请联系管理员重新授权。",
                    "error",
                )
            else:
                _flash(request, "账号或密码错误", "error")
            return _redirect(f"{prefix}/login")

        user.last_login_at = utcnow()
        add_audit_log(db, user, None, "login", "账号登录", request)
        db.commit()
        request.session.clear()
        request.session["user_id"] = user.id
        ensure_csrf_token(request.session)
        if prefix == "/admin" and not user.is_admin:
            request.session.clear()
            _flash(request, "管理员入口仅限管理员账号使用", "error")
            return _redirect("/admin/login")
        if claimed_access is not None:
            _flash(
                request,
                f"卡密已绑定群 {claimed_access.group_id}，已初始化默认群聊功能。",
                "success",
            )
            return _redirect(_group_path(user, claimed_access.group_id))
        return _redirect(_role_home(user))

    @app.get("/forgot-password", include_in_schema=False)
    def legacy_forgot_password():
        return _redirect("/user/forgot-password")

    @app.get("/user/forgot-password", response_class=HTMLResponse)
    @app.get("/admin/forgot-password", response_class=HTMLResponse)
    def forgot_password_page(request: Request, db: Session = Depends(get_db)):
        current = _current_user(request, db)
        if current:
            return _redirect(_role_home(current))
        prefix = _auth_prefix(request)
        return templates.TemplateResponse(
            request=request,
            name="admin_forgot_password.html" if prefix == "/admin" else "forgot_password.html",
            context=_template_context(
                request,
                reset_email=str(request.session.get("password_reset_email", "")),
                auth_prefix=prefix,
            ),
        )

    @app.post("/user/forgot-password/code")
    @app.post("/admin/forgot-password/code")
    async def request_password_reset(request: Request, db: Session = Depends(get_db)):
        prefix = _auth_prefix(request)
        form = await _validated_form(request)
        try:
            reset_email = validate_email(str(form.get("email", "")))
            target = db.scalar(
                select(User).where(User.email == reset_email, User.is_active.is_(True))
            )
            if target is not None and bool(target.is_admin) != (prefix == "/admin"):
                raise PortalError("请使用该账号所属区域的密码找回入口")
            email = request_password_reset_code(
                db,
                settings,
                reset_email,
                request.client.host if request.client else "",
            )
            db.commit()
            request.session["password_reset_email"] = email
            request.session["password_reset_scope"] = prefix
            _flash(request, "找回验证码已发送，请查看邮箱", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(f"{prefix}/forgot-password")

    @app.post("/user/forgot-password")
    @app.post("/admin/forgot-password")
    async def reset_password_by_email(request: Request, db: Session = Depends(get_db)):
        prefix = _auth_prefix(request)
        form = await _validated_form(request)
        try:
            if request.session.get("password_reset_scope") != prefix:
                raise PortalError("请从当前入口重新获取邮箱验证码")
            email = validate_email(str(form.get("email", "")))
            password = validate_password(str(form.get("password", "")))
            if password != str(form.get("password_confirm", "")):
                raise PortalError("两次输入的密码不一致")
            user = db.scalar(select(User).where(User.email == email, User.is_active.is_(True)))
            if user is None:
                raise PortalError("该邮箱没有可找回的有效账号")
            if bool(user.is_admin) != (prefix == "/admin"):
                raise PortalError("请使用该账号所属区域的密码找回入口")
            consume_password_reset_code(
                db,
                settings,
                email,
                str(form.get("email_code", "")),
            )
            user.password_hash = hash_password(password)
            add_audit_log(
                db,
                user,
                None,
                "password_reset_email",
                "通过邮箱验证码重置密码",
                request,
            )
            db.commit()
        except VerificationCodeError as exc:
            db.commit()
            _flash(request, str(exc), "error")
            return _redirect(f"{prefix}/forgot-password")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
            return _redirect(f"{prefix}/forgot-password")

        request.session.clear()
        _flash(request, "密码已重置，请使用新密码登录", "success")
        return _redirect(f"{prefix}/login")

    @app.get("/register", include_in_schema=False)
    def legacy_register():
        return _redirect("/user/register")

    @app.get("/user/register", response_class=HTMLResponse)
    def register_page(request: Request, db: Session = Depends(get_db)):
        current = _current_user(request, db)
        if current:
            return _redirect(_role_home(current))
        return templates.TemplateResponse(
            request=request,
            name="register.html",
            context=_template_context(
                request,
                registration_email=str(request.session.get("registration_email", "")),
                auth_prefix="/user",
            ),
        )

    @app.post("/user/register/code")
    async def request_register_code(request: Request, db: Session = Depends(get_db)):
        current = _current_user(request, db)
        if current is not None:
            _flash(request, "已登录账号不能创建新的客户账号", "warning")
            return _redirect(_role_home(current))
        form = await _validated_form(request)
        try:
            email = request_registration_code(
                db,
                settings,
                str(form.get("email", "")),
                request.client.host if request.client else "",
            )
            db.commit()
            request.session["registration_email"] = email
            _flash(request, "验证码已发送，请查看邮箱（有效期以邮件提示为准）", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect("/user/register")

    @app.post("/user/register")
    async def register(request: Request, db: Session = Depends(get_db)):
        current = _current_user(request, db)
        if current is not None:
            _flash(request, "已登录账号不能创建新的客户账号", "warning")
            return _redirect(_role_home(current))
        form = await _validated_form(request)
        try:
            username = validate_username(str(form.get("username", "")))
            email = validate_email(str(form.get("email", "")))
            password = validate_password(str(form.get("password", "")))
            if password != str(form.get("password_confirm", "")):
                raise PortalError("两次输入的密码不一致")
            if db.scalar(select(User).where(User.username == username)):
                raise PortalError("该账号已经注册")
            if db.scalar(select(User).where(User.email == email)):
                raise PortalError("该邮箱已经注册，请直接登录")
            consume_registration_code(
                db,
                settings,
                email,
                str(form.get("email_code", "")),
            )

            user = User(
                username=username,
                email=email,
                password_hash=hash_password(password),
            )
            db.add(user)
            db.flush()
            add_audit_log(
                db,
                user,
                None,
                "email_register",
                "通过邮箱验证码注册网页账号",
                request,
            )
            db.commit()
        except VerificationCodeError as exc:
            # Expiry and incorrect-attempt counters must be retained; otherwise
            # a caller could retry the same code without a limit.
            db.commit()
            _flash(request, str(exc), "error")
            return _redirect("/user/register")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
            return _redirect("/user/register")
        except IntegrityError:
            db.rollback()
            _flash(request, "账号或邮箱已经注册", "error")
            return _redirect("/user/register")

        request.session.clear()
        request.session["user_id"] = user.id
        ensure_csrf_token(request.session)
        _flash(request, "注册成功，请先登记群内已激活的授权卡密", "success")
        return _redirect("/user")

    @app.post("/user/logout")
    @app.post("/admin/logout")
    async def logout(request: Request, db: Session = Depends(get_db)):
        scoped_user = _require_user(request, db)
        if isinstance(scoped_user, RedirectResponse):
            return scoped_user
        await _validated_form(request)
        user = _current_user(request, db)
        if user:
            add_audit_log(db, user, None, "logout", "账号退出", request)
            db.commit()
        request.session.clear()
        return _redirect("/admin/login" if scoped_user.is_admin else "/user/login")

    @app.get("/dashboard", include_in_schema=False)
    def legacy_dashboard(request: Request, db: Session = Depends(get_db)):
        return _redirect(_role_home(_current_user(request, db)))

    @app.get("/user", response_class=HTMLResponse)
    @app.get("/user/dashboard", response_class=HTMLResponse)
    def dashboard(request: Request, db: Session = Depends(get_db)):
        user = _require_customer(request, db)
        if isinstance(user, RedirectResponse):
            return user
        if user.is_admin:
            return _redirect("/admin")
        groups = list_user_groups(db, user.id)
        group_search = (
            str(request.query_params.get("group_search", ""))
            .replace("\r", " ")
            .replace("\n", " ")
            .strip()[:64]
        )
        filtered_groups = groups
        if group_search:
            needle = group_search.casefold()
            filtered_groups = [
                item
                for item in groups
                if needle in str(getattr(item.get("access"), "group_id", "")).casefold()
                or needle in str(item.get("group_display_name", "")).casefold()
            ]
        group_pagination = _pagination_context(
            request,
            len(filtered_groups),
            page_param="group_page",
            page_size=25,
        )
        start = (group_pagination["page"] - 1) * group_pagination["page_size"]
        display_groups = filtered_groups[
            start : start + group_pagination["page_size"]
        ]
        logs = list(
            db.scalars(
                select(AuditLog)
                .where(AuditLog.user_id == user.id)
                .order_by(AuditLog.created_at.desc())
                .limit(8)
            )
        )
        return templates.TemplateResponse(
            request=request,
            name="dashboard.html",
            context=_template_context(
                request,
                user,
                groups=groups,
                display_groups=display_groups,
                group_search=group_search,
                group_pagination=group_pagination,
                logs=logs,
            ),
        )

    @app.get("/user/sync-status")
    def dashboard_sync_status(request: Request, db: Session = Depends(get_db)):
        user = _require_customer(request, db)
        if isinstance(user, RedirectResponse):
            return user
        group_ids = [str(value) for value in db.scalars(select(GroupAccess.group_id).where(
            GroupAccess.user_id == user.id,
        ).order_by(GroupAccess.group_id))]
        snapshots = remote_store.list_sync_snapshots(db, group_ids)
        states = remote_store.list_sync_client_states(db, group_ids)
        liveness = get_execution_client_liveness_map(db)
        groups = []
        summary = {"online": 0, "offline": 0, "pending": 0, "refresh": 0, "errors": 0, "attention": 0}
        for group_id in group_ids:
            snapshot = snapshots.get(group_id)
            sync = _safe_sync_state(
                snapshot, settings.offline_after_seconds,
                liveness.get(str(getattr(snapshot, "client_id", "") or "")),
                client_states=states.get(group_id, []), client_liveness=liveness,
            )
            error = sync.get("status") in {"error", "unavailable", "protected", "partial"} or bool(sync.get("refresh_stalled"))
            summary["online" if sync.get("online") else "offline"] += 1
            summary["pending"] += bool(sync.get("pending"))
            summary["refresh"] += bool(sync.get("refresh_requested"))
            summary["errors"] += error
            summary["attention"] += bool(error or sync.get("pending") or sync.get("refresh_requested") or not sync.get("online"))
            groups.append({"group_id": group_id, "sync": {key: sync.get(key) for key in SYNC_STATUS_PUBLIC_FIELDS}})
        return JSONResponse({"groups": groups, "summary": summary, "server_time": utcnow().isoformat(timespec="seconds")}, headers={"Cache-Control": "private, no-store"})

    @app.post("/user/sync-refresh")
    async def request_all_user_group_sync_refresh(
        request: Request, db: Session = Depends(get_db)
    ):
        """Queue a pull-only Windows refresh for every group owned by a customer.

        The portal never tries to connect back to a home Windows machine.  It
        stores an idempotent hint here; the authenticated AstrBot heartbeat
        picks it up, performs one full local upload, and clears the hint.
        Groups that have not reached the portal at all are covered by the
        existing ``missing_group_ids`` reconciliation response on that same
        heartbeat.
        """

        user = _require_customer(request, db)
        if isinstance(user, RedirectResponse):
            return user
        await _validated_form(request)
        if settings.data_mode != "remote":
            _flash(request, "当前网页与本地插件直连，无需请求远程同步。", "info")
            return _redirect("/user#sync-summary")

        group_ids = list(
            db.scalars(
                select(GroupAccess.group_id)
                .where(GroupAccess.user_id == user.id)
                .order_by(GroupAccess.group_id)
            )
        )
        if not group_ids:
            _flash(request, "当前账号还没有已登记的分群，暂时不能请求同步。", "info")
            return _redirect("/user#sync-summary")

        try:
            snapshot_count = int(
                db.scalar(
                    select(func.count())
                    .select_from(GroupConfigSnapshot)
                    .where(GroupConfigSnapshot.group_id.in_(group_ids))
                )
                or 0
            )
            requested = remote_store.request_group_refresh(db, group_ids)
            add_audit_log(
                db,
                user,
                None,
                "portal_bulk_sync_refresh_requested",
                f"请求 Windows 补传 {len(group_ids)} 个已绑定分群配置",
                request,
                {
                    "group_count": len(group_ids),
                    "refresh_requested": requested,
                    "snapshot_count": snapshot_count,
                },
            )
            db.commit()
        except SQLAlchemyError:
            db.rollback()
            logger.exception("Unable to queue customer sync refresh user_id=%s", user.id)
            _flash(request, "同步请求暂时无法保存，请稍后重试。", "error")
            return _redirect("/user#sync-summary")

        missing_count = max(0, len(group_ids) - snapshot_count)
        if requested:
            message = f"已请求 Windows 补传 {requested} 个分群配置。"
        else:
            message = "已登记的分群配置已在等待 Windows 同步，无需重复请求。"
        if missing_count:
            message += f"另有 {missing_count} 个分群尚未首次上传，Windows 下次心跳会自动发现并补传。"
        else:
            message += "Windows 电脑联网后会在下一轮同步中自动完成。"
        _flash(request, message, "success" if requested else "info")
        return _redirect("/user#sync-summary")

    @app.get("/user/feedback", response_class=HTMLResponse)
    def user_feedback(request: Request, db: Session = Depends(get_db)):
        """Show a customer's own reports and the administrator's response."""

        user = _require_customer(request, db)
        if isinstance(user, RedirectResponse):
            return user
        feedback_total = int(
            db.scalar(
                select(func.count())
                .select_from(PortalFeedback)
                .where(PortalFeedback.user_id == user.id)
            )
            or 0
        )
        feedback_pagination = _pagination_context(
            request, feedback_total, page_size=20
        )
        feedback_offset = (
            feedback_pagination["page"] - 1
        ) * feedback_pagination["page_size"]
        feedback_items = list(
            db.scalars(
                select(PortalFeedback)
                .where(PortalFeedback.user_id == user.id)
                .order_by(PortalFeedback.created_at.desc(), PortalFeedback.id.desc())
                .offset(feedback_offset)
                .limit(feedback_pagination["page_size"])
            )
        )
        groups = list(
            db.scalars(
                select(GroupAccess)
                .where(GroupAccess.user_id == user.id)
                .order_by(GroupAccess.group_id)
            )
        )
        return templates.TemplateResponse(
            request=request,
            name="user_feedback.html",
            context=_template_context(
                request,
                user,
                feedback_items=feedback_items,
                feedback_pagination=feedback_pagination,
                feedback_total=feedback_total,
                groups=groups,
                feedback_categories=FEEDBACK_CATEGORIES,
                feedback_statuses=FEEDBACK_STATUSES,
            ),
        )

    @app.get("/user/feedback/{feedback_id}", response_class=HTMLResponse)
    def user_feedback_detail(
        feedback_id: int, request: Request, db: Session = Depends(get_db)
    ):
        """Render one customer's report without exposing other accounts."""

        user = _require_customer(request, db)
        if isinstance(user, RedirectResponse):
            return user
        feedback = db.get(PortalFeedback, feedback_id)
        if feedback is None or feedback.user_id != user.id:
            _flash(request, "反馈记录不存在或无权查看", "error")
            return _redirect("/user/feedback")
        return templates.TemplateResponse(
            request=request,
            name="user_feedback_detail.html",
            context=_template_context(
                request,
                user,
                feedback=feedback,
                feedback_categories=FEEDBACK_CATEGORIES,
                feedback_statuses=FEEDBACK_STATUSES,
            ),
        )

    @app.post("/user/feedback")
    async def submit_user_feedback(
        request: Request,
        background_tasks: BackgroundTasks,
        db: Session = Depends(get_db),
    ):
        """Persist feedback first, then send its notification asynchronously."""

        user = _require_customer(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        try:
            category = str(form.get("category", "other")).strip().lower()
            if category not in FEEDBACK_CATEGORIES:
                raise PortalError("反馈分类无效")
            raw_group_id = str(form.get("group_id", "")).strip()
            group_id = validate_group_id(raw_group_id) if raw_group_id else None
            if group_id is not None and get_user_group(db, user.id, group_id) is None:
                raise PortalError("只能选择当前账号已登记的分群")
            subject = _clean_feedback_text(
                form.get("subject"), label="反馈主题", maximum=160, single_line=True
            )
            content = _clean_feedback_text(
                form.get("content"), label="反馈内容", maximum=8000
            )
            feedback = PortalFeedback(
                user_id=user.id,
                group_id=group_id,
                category=category,
                subject=subject,
                content=content,
            )
            db.add(feedback)
            db.flush()
            recipient = get_feedback_recipient(db)
            feedback.email_state = "queued" if recipient else "not_configured"
            add_audit_log(
                db,
                user,
                group_id,
                "feedback_submit",
                f"提交用户反馈 #{feedback.id}",
                request,
                {"feedback_id": feedback.id, "category": category},
            )
            db.commit()
            if recipient:
                background_tasks.add_task(
                    _deliver_feedback_notification, feedback.id, recipient, settings
                )
                _flash(request, "反馈已提交，管理员会收到邮件通知。", "success")
            else:
                _flash(
                    request,
                    "反馈已提交，管理员尚未配置通知邮箱；记录已保存在后台。",
                    "success",
                )
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect("/user/feedback")

    @app.post("/user/licenses/claim")
    async def claim_license(request: Request, db: Session = Depends(get_db)):
        user = _require_customer(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        try:
            access = claim_activated_card(
                db,
                user,
                str(form.get("license_key", "")),
                settings,
            )
            group_id = access.group_id
            add_audit_log(
                db,
                user,
                group_id,
                "license_claim",
                "登记群聊已激活卡密",
                request,
            )
            db.commit()
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        except IntegrityError:
            db.rollback()
            _flash(request, "该授权卡密或对应群已经绑定其他账号", "error")
        else:
            _flash(request, f"已登记群 {group_id} 的授权卡密", "success")
            # A successful claim is immediately actionable.  Taking the
            # customer straight to the group page makes the account/password
            # and group-card roles clear, and avoids looking like the card was
            # accepted but no editable configuration was opened.
            return _redirect(_group_path(user, group_id, "#feature-rcon" if access.role == "rcon" else ""))
        return _redirect("/user")


    @app.post("/user/account/password")
    @app.post("/admin/account/password")
    async def change_password(request: Request, db: Session = Depends(get_db)):
        # Keep the credential-management endpoints role-scoped just like the
        # surrounding page namespaces.  A customer session must not invoke an
        # admin action by changing the URL, and an administrator should use
        # the dedicated admin form rather than crossing into /user.
        user = (
            _require_admin(request, db)
            if request.url.path.startswith("/admin/")
            else _require_customer(request, db)
        )
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        current = str(form.get("current_password", ""))
        new_password = str(form.get("new_password", ""))
        try:
            if not verify_password(current, user.password_hash):
                raise PortalError("当前密码错误")
            validate_password(new_password)
            if new_password != str(form.get("new_password_confirm", "")):
                raise PortalError("两次输入的新密码不一致")
            user.password_hash = hash_password(new_password)
            add_audit_log(db, user, None, "password_change", "修改账号密码", request)
            db.commit()
            # A session authenticated with the old password must not remain
            # usable after a credential change.  Clear it only after the
            # database transaction succeeds so a failed save never signs the
            # user out unnecessarily.  ``_flash`` then starts a fresh session
            # solely to carry the one-time login notice.
            request.session.clear()
            _flash(request, "密码修改成功，请使用新密码重新登录", "success")
            return _redirect("/admin/login" if user.is_admin else "/user/login")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect("/admin" if user.is_admin else "/user")

    def _appearance_prefix(user: User) -> str:
        return "/admin/appearance" if user.is_admin else "/user/appearance"

    async def _store_theme_upload(form, field: str, user: User, db: Session):
        """Store one uploaded image without copying the original into RAM."""

        upload = form.get(field)
        if upload is None or not str(getattr(upload, "filename", "")).strip():
            return None
        source = getattr(upload, "file", None)
        if not callable(getattr(source, "read", None)) or not callable(
            getattr(source, "seek", None)
        ):
            raise PortalError("背景图片上传格式无效")
        try:
            # Starlette's UploadFile is a spooled temporary file. Passing its
            # underlying seekable stream into Pillow avoids the former
            # ``await upload.read()`` whole-file memory copy.
            prepared = await run_in_threadpool(
                theme_service.prepare_theme_asset_stream, source
            )
        finally:
            closer = getattr(upload, "close", None)
            if callable(closer):
                await closer()
        return theme_service.store_prepared_theme_asset(
            db,
            user,
            prepared,
            is_shared=str(form.get(f"{field}_shared", "")) == "on",
        )

    async def _store_reply_uploads(form, group_id: str, user: User, db: Session):
        """Validate and store selected automatic-reply images atomically.

        The returned entries contain only a database ID and a checksum.  The
        Windows bot later downloads the bytes through its authenticated sync
        channel; a temporary browser file path, image URL or base64 value is
        never written into the group configuration.
        """

        raw_uploads = list(form.getlist("images")) if hasattr(form, "getlist") else []
        uploads = [
            upload
            for upload in raw_uploads
            if str(getattr(upload, "filename", "") or "").strip()
        ]
        if len(uploads) > reply_asset_service.MAX_REPLY_IMAGES_PER_RULE:
            raise PortalError(
                f"每条自动回复最多上传 {reply_asset_service.MAX_REPLY_IMAGES_PER_RULE} 张图片"
            )
        if not uploads:
            return None
        prepared_assets = []
        total_size = 0
        for upload in uploads:
            source = getattr(upload, "file", None)
            if not callable(getattr(source, "read", None)) or not callable(
                getattr(source, "seek", None)
            ):
                raise PortalError("自动回复图片上传格式无效")
            try:
                prepared = await run_in_threadpool(
                    reply_asset_service.prepare_reply_asset_stream, source
                )
            except ValueError as exc:
                raise PortalError(str(exc)) from None
            finally:
                closer = getattr(upload, "close", None)
                if callable(closer):
                    await closer()
            total_size += len(prepared.image_data)
            if total_size > reply_asset_service.MAX_REPLY_ASSET_TOTAL_BYTES:
                raise PortalError("本条自动回复图片总请求超过服务器允许的大小")
            prepared_assets.append(prepared)

        return [
            reply_asset_service.asset_reference(
                reply_asset_service.store_prepared_reply_asset(
                    db, group_id, user.id, prepared
                )
            )
            for prepared in prepared_assets
        ]

    @app.get("/user/appearance", response_class=HTMLResponse)
    @app.get("/admin/appearance", response_class=HTMLResponse)
    def appearance_settings(request: Request, db: Session = Depends(get_db)):
        if request.url.path.startswith("/admin/"):
            user = _require_admin(request, db)
        else:
            user = _require_customer(request, db)
        if isinstance(user, RedirectResponse):
            return user
        if user.is_admin and request.url.path.startswith("/user/"):
            return _redirect("/admin/appearance")
        return templates.TemplateResponse(
            request=request,
            name="appearance.html",
            context=_template_context(
                request,
                user,
                appearance_prefix=_appearance_prefix(user),
                preference=theme_service.preference_view(db, user),
                selectable_assets=theme_service.list_selectable_assets(db, user),
                owned_assets=theme_service.list_owned_assets(db, user),
                central_assets=(theme_service.list_central_assets(db) if user.is_admin else []),
            ),
        )

    @app.post("/user/appearance")
    @app.post("/admin/appearance")
    async def save_appearance_settings(request: Request, db: Session = Depends(get_db)):
        if request.url.path.startswith("/admin/"):
            user = _require_admin(request, db)
        else:
            user = _require_customer(request, db)
        if isinstance(user, RedirectResponse):
            return user
        if user.is_admin and request.url.path.startswith("/user/"):
            return _redirect("/admin/appearance")
        form = await _validated_form(request)
        try:
            day_asset = await _store_theme_upload(form, "day_image", user, db)
            night_asset = await _store_theme_upload(form, "night_image", user, db)
            preference = theme_service.save_theme_preference(
                db,
                user,
                form.get("mode", "auto"),
                day_asset.id if day_asset is not None else form.get("day_asset_id"),
                night_asset.id if night_asset is not None else form.get("night_asset_id"),
            )
            add_audit_log(
                db,
                user,
                None,
                "portal_appearance_save",
                "更新网页昼夜背景与切换模式",
                request,
                {
                    "mode": preference.mode,
                    "day_asset_id": preference.day_asset_id,
                    "night_asset_id": preference.night_asset_id,
                    "uploaded_day": day_asset is not None,
                    "uploaded_night": night_asset is not None,
                },
            )
            db.commit()
            _flash(request, "网页外观已保存；背景仅保存在服务器数据库，不会同步给机器人", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(_appearance_prefix(user))

    @app.post("/user/appearance/assets/{asset_id}/sharing")
    @app.post("/admin/appearance/assets/{asset_id}/sharing")
    async def update_appearance_asset_sharing(
        asset_id: int, request: Request, db: Session = Depends(get_db)
    ):
        if request.url.path.startswith("/admin/"):
            user = _require_admin(request, db)
        else:
            user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        if user.is_admin and request.url.path.startswith("/user/"):
            return _redirect("/admin/appearance")
        form = await _validated_form(request)
        try:
            shared = str(form.get("is_shared", "")) == "on"
            asset = theme_service.set_asset_sharing(db, user, asset_id, shared)
            add_audit_log(
                db,
                user,
                None,
                "portal_appearance_share",
                f"{'允许' if shared else '停止允许'}其他用户使用背景图片",
                request,
                {"asset_id": asset.id, "is_shared": asset.is_shared},
            )
            db.commit()
            _flash(request, "背景图片共享设置已保存", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(_appearance_prefix(user))

    @app.post("/user/appearance/assets/{asset_id}/delete")
    @app.post("/admin/appearance/assets/{asset_id}/delete")
    async def delete_appearance_asset(
        asset_id: int, request: Request, db: Session = Depends(get_db)
    ):
        if request.url.path.startswith("/admin/"):
            user = _require_admin(request, db)
        else:
            user = _require_customer(request, db)
        if isinstance(user, RedirectResponse):
            return user
        if user.is_admin and request.url.path.startswith("/user/"):
            return _redirect("/admin/appearance")
        await _validated_form(request)
        try:
            asset = theme_service.delete_theme_asset(db, user, asset_id)
            add_audit_log(
                db,
                user,
                None,
                "portal_appearance_delete",
                "删除网页背景图片",
                request,
                {"asset_id": asset.id, "owner_user_id": asset.owner_user_id},
            )
            db.commit()
            _flash(request, "背景图片已删除，引用它的昼夜背景已清空", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(_appearance_prefix(user))

    @app.get("/theme/assets/{asset_id}")
    def serve_theme_asset(
        asset_id: int, request: Request, db: Session = Depends(get_db)
    ):
        """Serve one private/shared raster only after authorization checks.

        Background assets are immutable after creation, so an ETag lets the
        browser keep the compact WebP locally and receive a zero-body 304 on a
        revisit. ``no-cache`` means authorization is still rechecked before a
        cached image can be reused; ``Vary: Cookie`` prevents a browser cache
        entry from being reused across portal sessions.
        """

        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        # Keep the large blob deferred unless the browser actually needs a
        # fresh body. A conditional request normally needs only metadata.
        asset = theme_service.get_accessible_asset(db, user, asset_id, load_data=False)
        if asset is None:
            return Response(status_code=404)
        etag = f'"{asset.sha256}"'
        headers = {
            "Cache-Control": "private, no-cache",
            "ETag": etag,
            "Vary": "Cookie",
        }
        requested_etags = {
            item.strip().removeprefix("W/")
            for item in request.headers.get("if-none-match", "").split(",")
            if item.strip()
        }
        if "*" in requested_etags or etag in requested_etags:
            return Response(status_code=304, headers=headers)
        return Response(
            content=asset.image_data,
            media_type=asset.content_type,
            headers=headers,
        )

    @app.get("/admin", response_class=HTMLResponse)
    def admin_dashboard(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        users = list(db.scalars(select(User).order_by(User.created_at.desc())))
        groups = list_admin_groups(db)
        console_settings = get_console_settings(db)
        stats = {
            "users": len(users),
            "active_users": sum(1 for item in users if item.is_active),
            "admins": sum(1 for item in users if item.is_admin),
            "groups": len(groups),
            "active_auth": sum(1 for item in groups if item["auth"]["active"]),
        }
        return templates.TemplateResponse(
            request=request,
            name="admin.html",
            context=_template_context(
                request,
                user,
                users=users,
                groups=groups,
                stats=stats,
                console_settings=console_settings,
                default_console_keywords=DEFAULT_CONSOLE_KEYWORDS,
                runner=get_runner_deployment(db),
            ),
        )

    @app.get("/admin/global-blacklist", response_class=HTMLResponse)
    def admin_global_blacklist(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        return templates.TemplateResponse(
            request=request,
            name="admin_global_blacklist.html",
            context=_template_context(
                request,
                user,
                blacklist=_global_blacklist_admin_view(db),
            ),
        )

    @app.post("/admin/global-blacklist")
    async def admin_global_blacklist_action(
        request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        action = str(form.get("action", "")).strip().lower()
        target_group_id = str(form.get("target_group_id", "")).strip()
        try:
            user_id = str(form.get("user_id", "")).strip()
            if not user_id.isdigit() or not 5 <= len(user_id) <= 20:
                raise PortalError("QQ号格式不正确，请填写 5-20 位数字")
            if action not in {"add_global_blacklist", "remove_global_blacklist"}:
                raise PortalError("未知全局黑名单操作")
            if settings.data_mode == "remote":
                target_group_id = validate_group_id(target_group_id)
                if target_group_id not in known_group_ids(db):
                    raise PortalError("请选择已同步的执行群")
                access = _owned_group_or_redirect(request, db, user, target_group_id, True)
                if isinstance(access, RedirectResponse):
                    return access

            if action == "add_global_blacklist":
                reason = _clean_feedback_text(
                    form.get("reason", ""),
                    label="拉黑原因",
                    maximum=240,
                    required=False,
                    single_line=True,
                )
                ban_type = str(form.get("ban_type", "permanent") or "permanent").strip().lower()
                if ban_type not in {"permanent", "temporary"}:
                    raise PortalError("全局黑名单类型无效")
                try:
                    duration = max(0, min(2592000, int(form.get("duration", 0) or 0)))
                except (TypeError, ValueError, OverflowError):
                    raise PortalError("临时黑名单时长无效")
                if ban_type == "temporary" and duration <= 0:
                    raise PortalError("临时全局黑名单必须设置有效时长")
            else:
                reason = ""
                ban_type = "permanent"
                duration = 0

            if settings.data_mode == "remote":
                request_id = uuid4().hex
                item = {
                    "action": action,
                    "request_id": request_id,
                    "created_at": int(unix_time()),
                    "user_id": user_id,
                }
                if action == "add_global_blacklist":
                    item.update(
                        {
                            "reason": reason,
                            "ban_type": ban_type,
                            "duration": duration if ban_type == "temporary" else 0,
                        }
                    )

                def mutate(config):
                    actions = config.get("portal_actions", [])
                    actions = list(actions) if isinstance(actions, list) else []
                    actions = [
                        entry
                        for entry in actions
                        if isinstance(entry, dict)
                        and str(entry.get("request_id", "")) != request_id
                    ]
                    actions.append(item)
                    config["portal_actions"] = actions[-32:]
                    return config

                remote_store.mutate_web_config(db, target_group_id, user.id, mutate)
                _snapshot_and_log(
                    request,
                    db,
                    user,
                    target_group_id,
                    "global_blacklist_action",
                    f"提交全局黑名单操作 {action}",
                    {
                        "action": action,
                        "user_id": user_id,
                        "ban_type": ban_type,
                        "duration": duration,
                        "request_id": request_id,
                    },
                )
                _flash(request, "操作已提交，Windows 在线后会执行并刷新全局黑名单。", "success")
            else:
                from ..qqadmin.blacklist import (
                    add_to_global_blacklist,
                    remove_from_global_blacklist,
                )

                if action == "add_global_blacklist":
                    if not add_to_global_blacklist(
                        user_id,
                        reason=reason,
                        operator_id=f"web:{user.id}",
                        ban_type=ban_type,
                        duration=duration if ban_type == "temporary" else 0,
                    ):
                        raise PortalError("全局黑名单保存失败")
                elif not remove_from_global_blacklist(
                    user_id,
                    unban_reason="网页解除全局黑名单",
                    unbanned_by=f"web:{user.id}",
                ):
                    raise PortalError("该用户不在全局黑名单中")
                add_audit_log(
                    db,
                    user,
                    target_group_id or None,
                    "global_blacklist_action",
                    f"网页执行全局黑名单操作 {action}",
                    request,
                    {"action": action, "user_id": user_id, "ban_type": ban_type, "duration": duration},
                )
                db.commit()
                _flash(request, "全局黑名单已更新。", "success")
        except (PortalError, ValueError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to update global blacklist from admin page request_id=%s",
                getattr(request.state, "request_id", ""),
            )
            _flash(request, "全局黑名单操作失败，请检查同步状态和 Windows 日志。", "error")
        return _redirect("/admin/global-blacklist")

    @app.get("/admin/users", response_class=HTMLResponse)
    def admin_users(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        search = request.query_params.get("q", "").strip()[:128]
        status = request.query_params.get("status", "")
        query = select(User)
        if search:
            matches = [
                User.username.icontains(search, autoescape=True),
                User.email.icontains(search, autoescape=True),
                User.groups.any(GroupAccess.group_id.contains(search, autoescape=True)),
            ]
            if re.fullmatch(r"[0-9]{1,10}", search):
                matches.append(User.id == int(search))
            query = query.where(or_(*matches))
        if status in {"active", "disabled"}:
            query = query.where(User.is_active.is_(status == "active"))
        total = db.scalar(select(func.count()).select_from(query.subquery())) or 0
        pager = _pagination_context(request, total, page_size=30)
        users = list(db.scalars(
            query.order_by(User.created_at.desc(), User.id.desc())
            .offset((pager["page"] - 1) * pager["page_size"])
            .limit(pager["page_size"])
        ))
        return templates.TemplateResponse(
            request=request,
            name="admin_users.html",
            context=_template_context(
                request, user, users=users, search=search, status=status, pagination=pager,
                counts=account_data_counts(db, [item.id for item in users]),
            ),
        )

    @app.get("/admin/groups", response_class=HTMLResponse)
    def admin_groups(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        group_search = (
            str(request.query_params.get("group_search", ""))
            .replace("\r", " ")
            .replace("\n", " ")
            .strip()[:64]
        )
        all_groups = list_admin_groups(db)
        filtered_groups = all_groups
        if group_search:
            needle = group_search.casefold()

            def matches(item):
                owner = item.get("owner")
                access = item.get("access")
                haystack = " ".join(
                    (
                        str(item.get("group_id", "")),
                        str(getattr(owner, "username", "")),
                        str(getattr(access, "card_mask", "")),
                    )
                )
                return needle in haystack.casefold()

            filtered_groups = [item for item in all_groups if matches(item)]
        group_pagination = _pagination_context(
            request,
            len(filtered_groups),
            page_param="group_page",
            page_size=30,
        )
        group_offset = (
            group_pagination["page"] - 1
        ) * group_pagination["page_size"]
        return templates.TemplateResponse(
            request=request,
            name="admin_groups.html",
            context=_template_context(
                request,
                user,
                groups=filtered_groups[
                    group_offset : group_offset + group_pagination["page_size"]
                ],
                group_search=group_search,
                group_total=len(filtered_groups),
                group_pagination=group_pagination,
            ),
        )

    @app.get("/admin/logs", response_class=HTMLResponse)
    def admin_logs(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        log_total = int(db.scalar(select(func.count()).select_from(AuditLog)) or 0)
        log_pagination = _pagination_context(
            request, log_total, page_param="log_page", page_size=50
        )
        log_offset = (log_pagination["page"] - 1) * log_pagination["page_size"]
        logs = list(
            db.scalars(
                select(AuditLog)
                .order_by(AuditLog.created_at.desc(), AuditLog.id.desc())
                .offset(log_offset)
                .limit(log_pagination["page_size"])
            )
        )
        return templates.TemplateResponse(
            request=request,
            name="admin_logs.html",
            context=_template_context(
                request,
                user,
                logs=logs,
                log_total=log_total,
                log_pagination=log_pagination,
            ),
        )

    @app.get("/admin/feedback", response_class=HTMLResponse)
    def admin_feedback(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        requested_status = str(request.query_params.get("status", "")).strip().lower()
        query = select(PortalFeedback).order_by(
            PortalFeedback.created_at.desc(), PortalFeedback.id.desc()
        )
        count_query = select(func.count()).select_from(PortalFeedback)
        if requested_status in FEEDBACK_STATUSES:
            query = query.where(PortalFeedback.status == requested_status)
            count_query = count_query.where(PortalFeedback.status == requested_status)
        feedback_total = int(db.scalar(count_query) or 0)
        feedback_pagination = _pagination_context(request, feedback_total, page_size=25)
        feedback_offset = (
            feedback_pagination["page"] - 1
        ) * feedback_pagination["page_size"]
        feedback_items = list(
            db.scalars(
                query.offset(feedback_offset).limit(feedback_pagination["page_size"])
            )
        )
        user_ids = {
            item.user_id for item in feedback_items if item.user_id is not None
        } | {
            item.handled_by for item in feedback_items if item.handled_by is not None
        }
        users_by_id = {}
        if user_ids:
            users_by_id = {
                item.id: item
                for item in db.scalars(select(User).where(User.id.in_(user_ids)))
            }
        return templates.TemplateResponse(
            request=request,
            name="admin_feedback.html",
            context=_template_context(
                request,
                user,
                feedback_items=feedback_items,
                users_by_id=users_by_id,
                feedback_categories=FEEDBACK_CATEGORIES,
                feedback_statuses=FEEDBACK_STATUSES,
                selected_status=requested_status,
                feedback_total=feedback_total,
                feedback_pagination=feedback_pagination,
            ),
        )

    @app.get("/admin/feedback/{feedback_id}", response_class=HTMLResponse)
    def admin_feedback_detail(
        feedback_id: int, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        feedback = db.get(PortalFeedback, feedback_id)
        if feedback is None:
            _flash(request, "反馈记录不存在或已删除", "error")
            return _redirect("/admin/feedback")
        reporter = db.get(User, feedback.user_id)
        handler = db.get(User, feedback.handled_by) if feedback.handled_by else None
        return templates.TemplateResponse(
            request=request,
            name="admin_feedback_detail.html",
            context=_template_context(
                request,
                user,
                feedback=feedback,
                reporter=reporter,
                handler=handler,
                feedback_categories=FEEDBACK_CATEGORIES,
                feedback_statuses=FEEDBACK_STATUSES,
            ),
        )

    @app.post("/admin/feedback/{feedback_id}")
    async def admin_update_feedback(
        feedback_id: int, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        feedback = db.get(PortalFeedback, feedback_id)
        if feedback is None:
            _flash(request, "反馈记录不存在或已删除", "error")
            return _redirect("/admin/feedback")
        try:
            status = str(form.get("status", "new")).strip().lower()
            if status not in FEEDBACK_STATUSES:
                raise PortalError("反馈状态无效")
            admin_reply = _clean_feedback_text(
                form.get("admin_reply"),
                label="处理意见",
                maximum=8000,
                required=False,
            )
            feedback.status = status
            feedback.admin_reply = admin_reply
            if status == "new":
                feedback.handled_by = None
                feedback.handled_at = None
            else:
                feedback.handled_by = user.id
                feedback.handled_at = utcnow()
            add_audit_log(
                db,
                user,
                feedback.group_id,
                "feedback_update",
                f"更新用户反馈 #{feedback.id} 状态",
                request,
                {"feedback_id": feedback.id, "status": status},
            )
            db.commit()
            _flash(request, f"反馈 #{feedback.id} 已更新", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect("/admin/feedback")

    @app.get("/admin/deployment", response_class=HTMLResponse)
    def admin_deployment(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        return templates.TemplateResponse(
            request=request,
            name="admin_deployment.html",
            context=_template_context(
                request,
                user,
                runner=get_runner_deployment(db),
                execution_control=get_execution_control(db),
                execution_clients=list_execution_clients(db),
            ),
        )

    @app.post("/admin/deployment")
    async def admin_save_deployment(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        action = str(form.get("action", "deployment")).strip()
        if action == "save_execution_control":
            try:
                control = save_execution_control(
                    db,
                    owner_ids=form.get("owner_ids", ""),
                    enforce_owner_ids=str(form.get("enforce_owner_ids", "")) == "on",
                    allow_new_clients=str(form.get("allow_new_clients", "")) == "on",
                    allowed_client_ids=form.get("allowed_client_ids", ""),
                    blocked_client_ids=form.get("blocked_client_ids", ""),
                    operator_id=user.id,
                )
                add_audit_log(
                    db,
                    user,
                    None,
                    "execution_control_update",
                    "更新中心主人与执行端控制策略",
                    request,
                    {"enforce_owner_ids": control["enforce_owner_ids"]},
                )
                db.commit()
                _flash(request, "中心控制策略已保存；执行端将在下一次同步时生效。", "success")
            except (ValueError, PortalError) as exc:
                db.rollback()
                _flash(request, str(exc), "error")
            return _redirect("/admin/deployment")

        if action == "set_client_access":
            client_id = str(form.get("client_id", "")).strip()[:64]
            if not client_id:
                _flash(request, "执行端编号不能为空", "error")
                return _redirect("/admin/deployment")
            control = get_execution_control(db)
            blocked = set(control["blocked_client_ids"])
            if str(form.get("client_action", "")) == "block":
                blocked.add(client_id)
                message = "已停用该执行端"
            else:
                blocked.discard(client_id)
                message = "已恢复该执行端"
            try:
                save_execution_control(
                    db,
                    owner_ids=control["owner_ids"],
                    enforce_owner_ids=control["enforce_owner_ids"],
                    allow_new_clients=control["allow_new_clients"],
                    allowed_client_ids=control["allowed_client_ids"],
                    blocked_client_ids=sorted(blocked),
                    operator_id=user.id,
                )
                add_audit_log(
                    db,
                    user,
                    None,
                    "execution_client_access_update",
                    message,
                    request,
                    {"client_id": client_id},
                )
                db.commit()
                _flash(request, f"{message}：{client_id}", "success")
            except (ValueError, PortalError) as exc:
                db.rollback()
                _flash(request, str(exc), "error")
            return _redirect("/admin/deployment")

        prepared = str(form.get("linux_migration_prepared", "")) == "on"
        runner = set_linux_migration_prepared(db, prepared, user.id)
        add_audit_log(
            db,
            user,
            None,
            "runner_migration_prepared",
            "已预留 Linux 执行端迁移" if prepared else "已取消 Linux 执行端迁移预留",
            request,
            {"linux_migration_prepared": prepared, "active_runner": runner["active_runner"]},
        )
        db.commit()
        _flash(
            request,
            "Linux 迁移接口已预留，当前机器人仍只在 Windows 上执行。"
            if prepared
            else "已取消 Linux 迁移预留；当前仍只在 Windows 上执行。",
            "success",
        )
        return _redirect("/admin/deployment")

    @app.get("/admin/music-sources", response_class=HTMLResponse)
    def admin_music_sources(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        return templates.TemplateResponse(
            request=request,
            name="admin_music_sources.html",
            context=_template_context(
                request,
                user,
                music_sources=get_music_source_services(
                    db, settings, include_secrets=False
                ),
            ),
        )

    @app.post("/admin/music-sources")
    async def admin_save_music_sources(
        request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        operation = str(form.get("operation", "") or "").strip().lower()
        if operation == "apply_defaults":
            try:
                save_music_source_services(
                    db,
                    soda_enabled=False,
                    soda_base_url="",
                    signer_enabled=True,
                    signer_url=MUSIC_CARD_DEFAULT_SIGN_URL,
                    platform_cookies={},
                    signer_cookie="",
                    settings=settings,
                    operator_id=user.id,
                )
                add_audit_log(
                    db,
                    user,
                    None,
                    "admin_music_sources",
                    "应用音乐源默认配置",
                    request,
                    {"signer_default_url": MUSIC_CARD_DEFAULT_SIGN_URL},
                )
                db.commit()
                _flash(
                    request,
                    "已应用默认音乐名片配置，Cookie 保持不变；Windows 将在下一次心跳获取。",
                    "success",
                )
            except (ValueError, PortalError) as exc:
                db.rollback()
                _flash(request, str(exc), "error")
            return _redirect("/admin/music-sources")
        if operation == "test_soda":
            try:
                current = get_music_source_services(db, settings, include_secrets=True)
                result = await run_in_threadpool(test_soda_music_source, current)
                _flash(
                    request,
                    str(result.get("message", "汽水音乐服务检测完成")),
                    "success" if result.get("success") else "error",
                )
            except ValueError as exc:
                _flash(request, str(exc), "error")
            return _redirect("/admin/music-sources")
        if operation == "test_signer":
            try:
                current = get_music_source_services(db, settings, include_secrets=True)
                result = await run_in_threadpool(test_music_card_signer, current)
                _flash(
                    request,
                    str(result.get("message", "音乐名片签名服务检测完成")),
                    "success" if result.get("success") else "error",
                )
            except ValueError as exc:
                _flash(request, str(exc), "error")
            return _redirect("/admin/music-sources")
        try:
            sources = save_music_source_services(
                db,
                soda_enabled=_form_checkbox(form, "soda_enabled"),
                soda_base_url=form.get("soda_base_url", ""),
                soda_api_key=form.get("soda_api_key", ""),
                signer_enabled=_form_checkbox(form, "signer_enabled"),
                signer_url=form.get("signer_url", ""),
                signer_api_key=form.get("signer_api_key", ""),
                platform_cookies={
                    provider: form.get(f"cookie_{provider}", "")
                    for provider in ("qq", "163", "kugou", "soda")
                },
                signer_cookie=form.get("signer_cookie", ""),
                settings=settings,
                operator_id=user.id,
            )
            audit_sources = get_music_source_services(
                db, settings, include_secrets=False
            )
            add_audit_log(
                db,
                user,
                None,
                "admin_music_sources",
                "更新音乐源和音乐名片签名设置",
                request,
                audit_sources,
            )
            db.commit()
            _flash(request, "音乐源服务已保存，Windows 将在下一次心跳获取配置。", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect("/admin/music-sources")

    @app.get("/admin/security", response_class=HTMLResponse)
    def admin_security(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        max_age = int(
            getattr(request.app.state, "session_max_age", settings.session_max_age)
        )
        return templates.TemplateResponse(
            request=request,
            name="admin_security.html",
            context=_template_context(
                request,
                user,
                session_max_age=max_age,
                session_max_age_text=format_session_max_age(max_age),
            ),
        )

    @app.post("/admin/security")
    async def admin_save_security(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        try:
            raw_max_age = str(form.get("session_max_age", "")).strip()
            if not raw_max_age.isdigit():
                raise PortalError("Cookie 有效期必须是整数秒数")
            value = save_session_max_age(db, raw_max_age, user.id)
            add_audit_log(
                db,
                user,
                None,
                "admin_security_settings",
                "更新浏览器 Cookie 有效期",
                request,
                {"session_max_age": value},
            )
            db.commit()
            request.app.state.session_max_age = value
            _flash(
                request,
                f"Cookie 有效期已保存为 {format_session_max_age(value)}",
                "success",
            )
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect("/admin/security")

    @app.get("/admin/update", response_class=HTMLResponse)
    def admin_update(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        return templates.TemplateResponse(
            request=request,
            name="admin_update.html",
            context=_template_context(
                request,
                user,
                update_status=_update_status_with_installed_release(),
                update_root=get_update_root(),
                deployment_history=get_update_history(),
            ),
        )

    @app.get("/admin/update/confirm", response_class=HTMLResponse)
    def confirm_online_update(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        if get_update_status().get("state") in {"queued", "installing"}:
            return _redirect("/admin/update")
        ticket = uuid4().hex
        request.session["online_update_confirmation"] = ticket
        return templates.TemplateResponse(request=request, name="admin_update_confirm.html",
            context=_template_context(request, user, confirmation=ticket))

    @app.get("/admin/update-log", response_class=HTMLResponse)
    def admin_update_log(request: Request, db: Session = Depends(get_db)):
        """Render shipped release notes for authenticated administrators."""

        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        return templates.TemplateResponse(
            request=request,
            name="admin_update_log.html",
            context=_template_context(
                request,
                user,
                releases=get_update_log(),
                deployment_history=get_update_history(),
                installed_release=get_installed_release_info(),
            ),
        )

    @app.get("/admin/update/status")
    def admin_update_status(request: Request, db: Session = Depends(get_db)):
        """Return root-worker update state to the administrator only.

        The update worker can restart this application while an administrator
        is viewing the page.  A small no-store JSON endpoint lets the browser
        poll and recover after that restart without exposing task state to
        customers or requiring a full HTML navigation during the handoff.
        """

        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        response = JSONResponse(_update_status_with_installed_release())
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.post("/admin/update")
    async def admin_upload_update(
        request: Request,
        background_tasks: BackgroundTasks,
        db: Session = Depends(get_db),
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        staged: dict[str, object] | None = None
        queue_scheduled = False
        queued_status: dict[str, str] | None = None
        try:
            code = str(form.get("update_authorization", ""))
            if form.get("source") == "online":
                ticket = request.session.pop("online_update_confirmation", "")
                if not ticket or ticket != form.get("confirmation"):
                    raise UpdateError("请重新点击在线更新并确认")
                installed = get_installed_release_info()
                staged = await stage_online_update(code, str(installed.get("version", "")))
            else:
                upload = form.get("update_package")
                if upload is None or not hasattr(upload, "read"):
                    raise UpdateError("请选择要上传的 Joker 网页部署 ZIP 包")
                staged = await stage_update_package(upload, code)
            add_audit_log(
                db,
                user,
                None,
                "portal_update_staged",
                "后台已接收网页更新包，等待服务器验证和排队",
                request,
                {
                    "filename": staged["filename"],
                    "size": staged["size"],
                    "release_version": staged["release_version"],
                },
            )
            db.commit()
            # The root watcher may restart this service after it receives the
            # request file. Add that final publication only after FastAPI has
            # sent the accepted response to Nginx.
            background_tasks.add_task(
                _queue_staged_update_after_response, str(staged["update_id"]), user.id
            )
            queue_scheduled = True
            queued_status = {
                "state": "queued",
                "message": "更新包已接收，正在等待独立服务器任务校验和安装。",
                "updated_at": "",
                "package": str(staged["filename"]),
            }
            _flash(
                request,
                "更新包已接收，服务器会在本次页面响应完成后验证、安装并重启网页服务。",
                "success",
            )
        except UpdateError as exc:
            db.rollback()
            if staged is not None and not queue_scheduled:
                discard_staged_update(str(staged["update_id"]))
            _flash(request, str(exc), "error")
        except Exception:
            db.rollback()
            if staged is not None and not queue_scheduled:
                discard_staged_update(str(staged["update_id"]))
            raise
        if queue_scheduled and queued_status is not None:
            # Do not issue a 303 here. A browser immediately follows a 303
            # with GET /admin/update, which can race the updater's service
            # restart and turn a successful upload into a misleading timeout.
            # The 202 page is fully sent before the watcher may begin work.
            return templates.TemplateResponse(
                request=request,
                name="admin_update.html",
                context=_template_context(
                    request,
                    user,
                    update_status={
                        **queued_status,
                        "installed_release": get_installed_release_info(),
                    },
                    update_root=get_update_root(),
                    update_queued=True,
                ),
                status_code=202,
                headers={"Cache-Control": "no-store"},
            )
        return _redirect("/admin/update")

    @app.get("/admin/users/{target_user_id}", response_class=HTMLResponse)
    def admin_user_detail(
        target_user_id: int, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        target = db.get(User, target_user_id)
        if target is None:
            _flash(request, "用户不存在", "error")
            return _redirect("/admin/users")
        groups = list_user_groups(db, target.id)
        logs = list(
            db.scalars(
                select(AuditLog)
                .where(AuditLog.user_id == target.id)
                .order_by(AuditLog.created_at.desc())
                .limit(100)
            )
        )
        return templates.TemplateResponse(
            request=request,
            name="admin_user.html",
            context=_template_context(
                request,
                user,
                target_user=target,
                groups=groups,
                counts=account_data_counts(db, [target.id])[target.id],
                logs=logs,
            ),
        )

    @app.post("/admin/users/{target_user_id}/console-access")
    async def admin_update_console_access(
        target_user_id: int, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        target = db.get(User, target_user_id)
        if target is None:
            _flash(request, "用户不存在", "error")
            return _redirect("/admin/users")
        enabled = str(form.get("enabled", "")) == "true"
        target.can_view_console = enabled
        add_audit_log(
            db,
            user,
            None,
            "admin_console_access",
            f"{'允许' if enabled else '禁止'}用户 {target.username} 查看运行日志",
            request,
            {"target_user_id": target.id, "enabled": enabled},
        )
        db.commit()
        _flash(request, "用户运行日志权限已更新", "success")
        return _redirect(f"/admin/users/{target_user_id}")

    @app.post("/admin/console-settings")
    async def admin_save_console_settings(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        try:
            console_settings = save_console_settings(
                db,
                enabled=str(form.get("enabled", "")) == "on",
                messages_enabled=str(form.get("messages_enabled", "")) == "on",
                retention=form.get("retention"),
                keywords=form.get("keywords"),
                operator_id=user.id,
            )
            add_audit_log(
                db,
                user,
                None,
                "admin_console_settings",
                "更新运行日志显示设置",
                request,
                {
                    "enabled": console_settings["enabled"],
                    "messages_enabled": console_settings["messages_enabled"],
                    "retention": console_settings["retention"],
                    "keyword_count": len(console_settings["keywords"]),
                },
            )
            db.commit()
            _flash(request, "运行日志显示设置已保存", "success")
        except ValueError as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect("/admin#console")

    @app.get("/admin/licenses", response_class=HTMLResponse)
    def admin_licenses(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        overview = get_admin_license_overview(db)
        return templates.TemplateResponse(
            request=request,
            name="admin_licenses.html",
            context=_template_context(request, user, **overview),
        )

    @app.get("/admin/email", response_class=HTMLResponse)
    def admin_email_settings(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        return templates.TemplateResponse(
            request=request,
            name="admin_email.html",
            context=_template_context(
                request,
                user,
                email_config=get_email_config_view(db),
            ),
        )

    @app.post("/admin/email")
    async def admin_save_email_settings(
        request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        try:
            config = save_email_config(db, settings, form, user.id)
            add_audit_log(
                db,
                user,
                None,
                "admin_email_config",
                "更新 SMTP 邮箱验证配置",
                request,
                {
                    "enabled": config["enabled"],
                    "host": config["host"],
                    "port": config["port"],
                    "transport": config["transport"],
                    "sender_email": config["sender_email"],
                },
            )
            db.commit()
            _flash(request, "邮箱配置已保存；SMTP 密码不会显示或写入操作日志", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect("/admin/email")

    @app.post("/admin/email/test")
    async def admin_test_email(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        try:
            recipient = str(form.get("test_email", ""))
            send_test_email(db, settings, recipient)
            add_audit_log(
                db,
                user,
                None,
                "admin_email_test",
                "发送 SMTP 测试邮件",
                request,
                {"recipient": recipient[:320]},
            )
            db.commit()
            _flash(request, "测试邮件已发送，请检查收件箱和垃圾邮箱", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect("/admin/email")







    # Group-scoped external integrations.  Credentials remain in the
    # account-isolated portal setting; only the selected profile's public
    # summary is ever rendered or written to the group projection.  Admins
    # may maintain the owner account's scoped profile from the admin group
    # page, which keeps the feature reachable without moving secrets into a
    # shared administrator setting.
















    @app.post("/admin/licenses/generate")
    async def admin_generate_licenses(
        request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        try:
            days = int(str(form.get("days", "")))
            count = int(str(form.get("count", "1")))
            generated = generate_admin_license_keys(days, count)
            add_audit_log(
                db,
                user,
                None,
                "admin_license_generate",
                f"生成 {len(generated)} 张 {'永久' if days == -1 else f'{days} 天'}卡密",
                request,
                {"days": days, "count": len(generated)},
            )
            db.commit()
            _flash(request, f"已生成 {len(generated)} 张卡密", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc) if str(exc) else "卡密参数无效", "error")
        return _redirect("/admin/licenses")

    @app.post("/admin/licenses/delete")
    async def admin_delete_unused_license(
        request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        card = str(form.get("license_key", ""))
        try:
            delete_unused_license_key(card)
            add_audit_log(
                db,
                user,
                None,
                "admin_license_delete",
                "删除一张未使用卡密",
                request,
            )
            db.commit()
            _flash(request, "未使用卡密已删除", "success")
        except PortalError as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect("/admin/licenses")

    @app.post("/admin/users/create")
    async def admin_create_user(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        try:
            username = validate_username(str(form.get("username", "")))
            password = validate_password(str(form.get("password", "")))
            role = str(form.get("role", "customer"))
            if role not in {"customer", "admin"}:
                raise PortalError("用户角色无效")
            if db.scalar(select(User).where(User.username == username)):
                raise PortalError("该账号已经存在")
            target = User(
                username=username,
                password_hash=hash_password(password),
                role=role,
                is_active=True,
            )
            db.add(target)
            db.flush()
            add_audit_log(
                db,
                user,
                None,
                "admin_user_create",
                f"创建{role}账号 {username}",
                request,
                {"target_user_id": target.id, "role": role},
            )
            db.commit()
            _flash(request, f"账号 {username} 已创建", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        except IntegrityError:
            db.rollback()
            _flash(request, "该账号已经存在", "error")
        return _redirect("/admin/users")

    @app.post("/admin/users/{target_user_id}/role")
    async def admin_update_user_role(
        target_user_id: int, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        target = db.get(User, target_user_id)
        role = str(form.get("role", ""))
        if target is None:
            _flash(request, "用户不存在", "error")
        elif role not in {"customer", "admin"}:
            _flash(request, "用户角色无效", "error")
        elif role == "customer" and not can_remove_admin(db, target, user):
            _flash(request, "不能降低自己的权限或移除最后一个有效管理员", "error")
        else:
            target.role = role
            add_audit_log(
                db,
                user,
                None,
                "admin_user_role",
                f"将用户 {target.username} 设置为 {role}",
                request,
                {"target_user_id": target.id, "role": role},
            )
            db.commit()
            _flash(request, "用户角色已更新", "success")
        return _redirect(f"/admin/users/{target_user_id}")

    @app.post("/admin/users/{target_user_id}/status")
    async def admin_update_user_status(
        target_user_id: int, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        target = db.get(User, target_user_id)
        enabled = str(form.get("enabled", "")) == "true"
        if target is None:
            _flash(request, "用户不存在", "error")
        elif not enabled and not can_remove_admin(db, target, user):
            _flash(request, "不能停用自己的账号或最后一个有效管理员", "error")
        else:
            target.is_active = enabled
            add_audit_log(
                db,
                user,
                None,
                "admin_user_status",
                f"{'启用' if enabled else '停用'}用户 {target.username}",
                request,
                {"target_user_id": target.id, "enabled": enabled},
            )
            db.commit()
            _flash(request, "用户状态已更新", "success")
        return _redirect(f"/admin/users/{target_user_id}")

    @app.post("/admin/users/{target_user_id}/password")
    async def admin_reset_user_password(
        target_user_id: int, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        target = db.get(User, target_user_id)
        try:
            if target is None:
                raise PortalError("用户不存在")
            new_password = validate_password(str(form.get("new_password", "")))
            if new_password != str(form.get("new_password_confirm", "")):
                raise PortalError("两次输入的新密码不一致")
            target.password_hash = hash_password(new_password)
            add_audit_log(
                db,
                user,
                None,
                "admin_password_reset",
                f"重置用户 {target.username} 的密码",
                request,
                {"target_user_id": target.id},
            )
            db.commit()
            _flash(request, "用户密码已重置", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(f"/admin/users/{target_user_id}")

    @app.post("/admin/groups/{group_id}/unbind")
    async def admin_unbind_group(
        group_id: str, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        await _validated_form(request)
        access = db.scalar(select(GroupAccess).where(GroupAccess.group_id == group_id))
        if access is None:
            _flash(request, "该群没有网页账号绑定", "warning")
        else:
            owner_name = access.user.username
            db.delete(access)
            add_audit_log(
                db,
                user,
                group_id,
                "admin_group_unbind",
                f"解除群 {group_id} 与用户 {owner_name} 的网页绑定",
                request,
            )
            db.commit()
            _flash(request, "网页群归属已解除，机器人授权和分群配置均已保留", "success")
        return _redirect("/admin/groups")

    @app.post("/user/groups/{group_id}/delete")
    @app.post("/admin/groups/{group_id}/delete")
    async def delete_portal_group(
        group_id: str, request: Request, db: Session = Depends(get_db)
    ):
        """Remove a web registration without deleting Windows group data."""

        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        try:
            group_id = validate_group_id(str(group_id))
        except ValueError as exc:
            _flash(request, str(exc), "error")
            return _redirect("/admin/groups" if user.is_admin else "/user")

        access = _owned_group_or_redirect(request, db, user, group_id)
        if isinstance(access, RedirectResponse):
            return access
        await _validated_form(request)
        target = db.scalar(select(GroupAccess).where(GroupAccess.group_id == group_id))
        if target is None:
            _flash(request, "该群没有网页登记记录", "warning")
        else:
            owner_name = target.user.username if target.user is not None else "未知账号"
            db.delete(target)
            add_audit_log(
                db,
                user,
                group_id,
                "portal_group_delete",
                f"删除网页群组登记 {group_id}",
                request,
                {
                    "owner": owner_name,
                    "runtime_data_preserved": True,
                    "meaning": "remove_web_registration_only",
                },
            )
            db.commit()
            _flash(
                request,
                f"群 {group_id} 已从网页账号移除；Windows 授权和本地群配置未删除",
                "success",
            )
        return _redirect("/admin/groups" if user.is_admin else "/user")

    @app.get("/admin/global", response_class=HTMLResponse)
    def admin_global_config(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        if settings.data_mode == "remote":
            _flash(
                request,
                "远程网页不修改本地 AstrBot 全局配置，请在本地插件设置中操作",
                "warning",
            )
            return _redirect("/admin")
        try:
            config = load_global_config()
            general_values = get_general_values(config)
            features = [
                {
                    "spec": spec,
                    "values": get_global_feature_values(spec.key, config),
                }
                for spec in FEATURE_BY_KEY.values()
                if any(not field.group_only for field in spec.fields)
            ]
        except ValueError as exc:
            _flash(request, str(exc), "error")
            return _redirect("/admin")
        return templates.TemplateResponse(
            request=request,
            name="admin_global.html",
            context=_template_context(
                request,
                user,
                general_fields=GENERAL_FIELDS,
                general_values=general_values,
                features=features,
                updated_at=config.get("_updated_at", 0),
                group_count=len(known_group_ids(db)),
            ),
        )

    @app.post("/admin/global/general")
    async def admin_update_global_general(
        request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        if settings.data_mode == "remote":
            raise PortalError("远程网页不能修改本地 AstrBot 全局配置")
        form = await _validated_form(request)
        try:
            values = {
                item.spec.key: parse_field_value(
                    item.spec,
                    form.get(item.spec.key),
                    item.spec.key in form,
                )
                for item in GENERAL_FIELDS
            }
            update_general_values(values)
            add_audit_log(
                db,
                user,
                None,
                "admin_global_general",
                "更新群管全局基础配置",
                request,
                values,
            )
            db.commit()
            _flash(request, "全局基础配置已保存", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect("/admin/global#global-general")

    @app.post("/admin/global/features/{feature_key}")
    async def admin_update_global_feature(
        feature_key: str, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        if settings.data_mode == "remote":
            raise PortalError("远程网页不能修改本地 AstrBot 全局配置")
        form = await _validated_form(request)
        spec = FEATURE_BY_KEY.get(feature_key)
        if spec is None:
            raise PortalError("未知全局功能模块")
        try:
            current_values = get_global_feature_values(feature_key)
            stats_section = form.get("stats_section") if feature_key == "stats" else None
            values = {
                field.key: (
                    current_values.get(field.key, field.default)
                    if field.group_only
                    or (stats_section == "steam-binding" and field.key not in STEAM_BINDING_FIELDS)
                    or (stats_section == "local-signin" and field.key in STEAM_BINDING_FIELDS)
                    else parse_field_value(
                        field,
                        form.getlist(field.key) if field.kind == "multichoice" else form.get(field.key),
                        field.key in form,
                    )
                )
                for field in spec.fields
            }
            update_global_feature_values(feature_key, values)
            add_audit_log(
                db,
                user,
                None,
                "admin_global_feature",
                f"更新全局{spec.label}默认配置",
                request,
                {feature_key: values},
            )
            db.commit()
            _flash(request, f"全局{spec.label}配置已保存", "success")
        except (ValueError, PortalError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        section = "steam-binding" if feature_key == "stats" and form.get("stats_section") == "steam-binding" else quote(feature_key)
        return _redirect(f"/admin/global#global-{section}")

    @app.post("/admin/global/sync")
    async def admin_sync_global(request: Request, db: Session = Depends(get_db)):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        if settings.data_mode == "remote":
            raise PortalError("远程网页不能执行本地全局配置同步")
        await _validated_form(request)
        try:
            count = sync_global_to_groups()
            add_audit_log(
                db,
                user,
                None,
                "admin_global_sync",
                f"同步全局配置到 {count} 个分群",
                request,
                {"group_count": count},
            )
            db.commit()
            _flash(request, f"全局配置已同步到 {count} 个分群", "success")
        except ValueError as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect("/admin/global")

    @app.get("/groups/{group_id}", include_in_schema=False)
    def legacy_group_detail(
        group_id: str, request: Request, db: Session = Depends(get_db)
    ):
        user = _current_user(request, db)
        if user is None:
            return _redirect("/user/login")
        return _redirect(_group_path(user, group_id))

    @app.get("/user/groups/{group_id}", response_class=HTMLResponse)
    @app.get("/admin/groups/{group_id}", response_class=HTMLResponse)
    def group_detail(group_id: str, request: Request, db: Session = Depends(get_db)):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, rcon=True)
        if isinstance(access, RedirectResponse):
            return access
        can_edit_rcon, rcon_block_reason = _rcon_edit_status(group_id, db)
        if request.headers.get("X-Gift-Inventory") == "1":
            if not (can_edit_rcon or user.is_admin):
                return JSONResponse({"detail": rcon_block_reason}, status_code=403)
            if remote_data_mode():
                # The snapshot is the complete compatibility copy. Only the gift feature is needed here.
                stock = db.scalar(select(GroupConfigSnapshot.config_json[("features", "gift_stock")]).where(
                    GroupConfigSnapshot.group_id == group_id)) or {}
            else:
                features = group_config_module().load_group_config(group_id).get("features")
                stock = features.get("gift_stock", {}) if isinstance(features, dict) else {}
            path = _group_path(user, group_id)
            inventory = _gift_inventory_context(request, group_id, stock, db, can_view=True, can_edit=can_edit_rcon, page_path=path)
            headers = {"Cache-Control": "private, no-store", "Vary": "X-Gift-Inventory, X-Gift-Catalog, Accept-Encoding"}
            if inventory["gift_page_revision"]:
                headers["ETag"] = f'W/"{inventory["gift_page_revision"]}"'
            if inventory.get("gift_not_modified"):
                return Response(status_code=304, headers=headers)
            return templates.TemplateResponse(
                request=request, name="_gift_inventory.html",
                context={**inventory, "products": inventory["gift_products"], "endpoint": path + "/features/gift_stock",
                         "csrf_token": ensure_csrf_token(request.session), "can_edit": can_edit_rcon},
                headers=headers,
            )
        # Rendering is deliberately read-only.  The portal must not queue a
        # Windows pull merely because a user opened or refreshed this page;
        # the explicit "request sync" action below is scoped to this group.
        try:
            view = get_group_view(group_id, db, include_members=False)
        except SQLAlchemyError:
            raise
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to build group view group_id=%s request_id=%s",
                group_id,
                getattr(request.state, "request_id", ""),
            )
            if remote_data_mode():
                return templates.TemplateResponse(
                    request=request,
                    name="error.html",
                    context=_template_context(
                        request, user, error="群配置读取失败，请稍后刷新。若问题持续，请联系管理员核对数据库快照。"
                    ),
                    status_code=503,
                )
            view = _fallback_group_view(group_id)
            try:
                view["auth"] = authorization_state(group_id, db)
            except Exception:
                db.rollback()
                logger.exception(
                    "Unable to load fallback group authorization group_id=%s request_id=%s",
                    group_id,
                    getattr(request.state, "request_id", ""),
                )
        if not isinstance(view, dict):
            view = _fallback_group_view(group_id)
        try:
            can_edit, edit_block_reason = _group_edit_status(
                group_id,
                db,
                auth=view.get("auth"),
                sync=view.get("sync"),
            )
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to determine group edit state group_id=%s request_id=%s",
                group_id,
                getattr(request.state, "request_id", ""),
            )
            can_edit = False
            edit_block_reason = "分群状态暂时无法确认，请刷新页面后重试。"
        rcon_only = not user.is_admin and access.role == "rcon"
        if rcon_only:
            can_edit = False
            edit_block_reason = "账号已登记本群 RCON 授权。"
            view = _rcon_only_view(group_id, view)
        view["runtime_panels"] = _filter_runtime_access(
            view.get("runtime_panels") or {}, rcon=can_edit_rcon or user.is_admin, group=not rcon_only
        )
        stats = view.get("stats_summary") or {}
        records = stats.pop("signin_records", [])
        if not isinstance(records, list):
            records = []
        elif not user.is_admin:
            records = [
                row for row in records if isinstance(row, dict)
                and (can_edit_rcon if _is_game_signin(row) else can_edit)
            ]
        from .sync_projection import project_group_config

        queued = view.get("config", {}).get("portal_actions", [])
        actions = project_group_config({"portal_actions": queued}).get(
            "portal_actions", []
        )
        signin_record_panels = _signin_record_panels(
            request, records, actions, stats.get("reset_errors", {})
        )
        requested_panel = request.headers.get("X-Signin-Panel")
        signin_templates = {
            "signin-records": "_signin_records.html",
            "rcon-signin-records": "_signin_records.html",
            "feature-stats": "_signin_recent.html",
            "rcon-signin": "_signin_recent.html",
            "stats-data": "_signin_standings.html",
        }
        if requested_panel in signin_templates:
            panel = signin_record_panels[
                1 if requested_panel.startswith("rcon-") else 0
            ]
            return templates.TemplateResponse(
                request=request,
                name=signin_templates[requested_panel],
                context={
                    "current_user": user,
                    "group_id": group_id,
                    "record_panel": panel,
                    "group_prefix": "/admin/groups"
                    if user.is_admin
                    else "/user/groups",
                    "csrf_token": ensure_csrf_token(request.session),
                    "can_edit": can_edit_rcon if requested_panel.startswith("rcon-") else can_edit,
                    "edit_block_reason": rcon_block_reason if requested_panel.startswith("rcon-") else edit_block_reason,
                    "stats_summary": stats,
                },
                headers={
                    "Cache-Control": "private, no-store",
                    "Vary": "X-Signin-Panel",
                },
            )
        try:
            console_settings = get_console_settings(db)
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to load console settings group_id=%s request_id=%s",
                group_id,
                getattr(request.state, "request_id", ""),
            )
            console_settings = {
                "enabled": False,
                "messages_enabled": False,
                "retention": 2000,
                "keywords": [],
                "suggested_keywords": list(DEFAULT_CONSOLE_KEYWORDS),
            }
        if not isinstance(console_settings, dict):
            console_settings = {}
        console_settings = {
            "enabled": bool(console_settings.get("enabled", False)),
            "messages_enabled": bool(console_settings.get("messages_enabled", False)),
            "retention": console_settings.get("retention", 2000),
            "keywords": console_settings.get("keywords", []),
            "suggested_keywords": console_settings.get(
                "suggested_keywords", list(DEFAULT_CONSOLE_KEYWORDS)
            ),
        }
        if not isinstance(console_settings["keywords"], list):
            console_settings["keywords"] = []
        if not isinstance(console_settings["suggested_keywords"], list):
            console_settings["suggested_keywords"] = list(DEFAULT_CONSOLE_KEYWORDS)
        console_filter = str(request.query_params.get("console_keywords", "")).strip()
        console_filter_keywords = normalize_console_keywords(console_filter)
        console_user_id = str(request.query_params.get("console_user_id", "")).strip()[:20]
        console_user_name = (
            str(request.query_params.get("console_user_name", ""))
            .replace("\r", " ")
            .replace("\n", " ")
            .strip()[:128]
        )
        console_start = str(request.query_params.get("console_start", "")).strip()[:40]
        console_end = str(request.query_params.get("console_end", "")).strip()[:40]
        console_start_at = _parse_console_datetime_filter(console_start)
        console_end_at = _parse_console_datetime_filter(console_end)
        console_filter_error = ""
        if console_start and console_start_at is None:
            console_filter_error = "开始时间格式不正确。"
        elif console_end and console_end_at is None:
            console_filter_error = "结束时间格式不正确。"
        elif (
            console_start_at is not None
            and console_end_at is not None
            and console_start_at > console_end_at
        ):
            console_filter_error = "开始时间不能晚于结束时间。"
        can_view_console = (
            not rcon_only and settings.data_mode == "remote" and user_can_view_console(user, console_settings)
        )
        console_events = []
        console_pagination = _pagination_context(
            request,
            0,
            page_param="console_page",
            page_size=50,
            anchor="#console-log",
        )
        if can_view_console:
            try:
                console_total = remote_store.count_console_events(
                    db,
                    group_id,
                    console_filter_keywords,
                    user_id=console_user_id,
                    user_name=console_user_name,
                    start_at=(
                        console_start_at
                        if console_start_at is not None
                        else console_start or None
                    ),
                    end_at=(
                        console_end_at
                        if console_end_at is not None
                        else console_end or None
                    ),
                )
                console_pagination = _pagination_context(
                    request,
                    console_total,
                    page_param="console_page",
                    page_size=50,
                    anchor="#console-log",
                )
                console_offset = (
                    console_pagination["page"] - 1
                ) * console_pagination["page_size"]
                console_events = remote_store.list_console_events(
                    db,
                    group_id,
                    console_filter_keywords,
                    user_id=console_user_id,
                    user_name=console_user_name,
                    # Invalid direct URL values deliberately yield no rows;
                    # never drop a malformed time filter and show unrelated
                    # runtime records from the current group.
                    start_at=(console_start_at if console_start_at is not None else console_start or None),
                    end_at=(console_end_at if console_end_at is not None else console_end or None),
                    limit=console_pagination["page_size"],
                    offset=console_offset,
                )
            except Exception:
                # A legacy/null CMD row must never prevent configuration forms
                # from loading. The next sync or an administrator can repair
                # the optional log independently of the group projection.
                db.rollback()
                logger.warning(
                    "Unable to load console events group_id=%s request_id=%s",
                    group_id,
                    getattr(request.state, "request_id", ""),
                    exc_info=True,
                )
                console_events = []
                console_pagination = _pagination_context(
                    request,
                    0,
                    page_param="console_page",
                    page_size=50,
                    anchor="#console-log",
                )
        try:
            if user.is_admin:
                clone_sources = known_group_ids(db)
            else:
                clone_sources = set(
                    db.scalars(
                        select(GroupAccess.group_id).where(GroupAccess.user_id == user.id, GroupAccess.role != "rcon")
                    )
                )
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to load clone sources group_id=%s request_id=%s",
                group_id,
                getattr(request.state, "request_id", ""),
            )
            clone_sources = set()
        clone_sources = sorted(
            (str(item) for item in clone_sources if str(item) != str(group_id)),
            key=lambda value: (len(value), value),
        )
        binding_filter = request.query_params.get("binding_filter", "").strip()[:80]
        bindings = stats.pop("steam_bindings", [])
        if not (user.is_admin or can_edit_rcon) or not isinstance(bindings, list):
            bindings = []
        if binding_filter:
            query = binding_filter.casefold()
            bindings = [
                row
                for row in bindings
                if query in row["user_id"]
                or query in row["steam_id"]
                or query in row["user_name"].casefold()
            ]
        binding_pagination = _pagination_context(
            request,
            len(bindings),
            page_param="binding_page",
            page_size=25,
            anchor="#steam-bindings",
        )
        start = (binding_pagination["page"] - 1) * binding_pagination["page_size"]
        binding_rows = [
            {**row, "bound_at_text": _format_runtime_timestamp(row.get("bound_at"))}
            for row in bindings[start : start + binding_pagination["page_size"]]
        ]
        gift_inventory = _gift_inventory_context(
            request, group_id, view.get("config", {}).get("features", {}).get("gift_stock", {}),
            db, can_view=can_edit_rcon or user.is_admin, can_edit=can_edit_rcon, page_path=_group_path(user, group_id),
        )
        return templates.TemplateResponse(
            request=request,
            name="group.html",
            headers={"Cache-Control": "private, no-store"},
            context=_template_context(
                request,
                user,
                group_id=group_id,
                group_prefix="/admin/groups" if user.is_admin else "/user/groups",
                access=access,
                can_edit=can_edit,
                rcon_only=rcon_only,
                can_edit_rcon=can_edit_rcon,
                rcon_block_reason=rcon_block_reason,
                edit_block_reason=edit_block_reason,
                can_view_console=can_view_console,
                console_enabled=console_settings["enabled"],
                console_events=console_events,
                console_pagination=console_pagination,
                binding_filter=binding_filter,
                binding_pagination=binding_pagination,
                binding_rows=binding_rows,
                **gift_inventory,
                signin_record_panels=signin_record_panels,
                console_filter=console_filter,
                console_user_id=console_user_id,
                console_user_name=console_user_name,
                console_start=console_start,
                console_end=console_end,
                console_filter_error=console_filter_error,
                console_keywords=console_settings["keywords"] or DEFAULT_CONSOLE_KEYWORDS,
                clone_sources=clone_sources,
                **view,
            ),
        )

    @app.post("/user/groups/{group_id}/clone")
    @app.post("/admin/groups/{group_id}/clone")
    async def clone_group(
        group_id: str, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        target_access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(target_access, RedirectResponse):
            return target_access
        form = await _validated_form(request)
        source_group_id = str(form.get("source_group_id", "")).strip()
        try:
            source_group_id = validate_group_id(source_group_id)
            if source_group_id == str(group_id):
                raise PortalError("源群和目标群不能相同")
            source_access = _owned_group_or_redirect(
                request, db, user, source_group_id, False
            )
            if isinstance(source_access, RedirectResponse):
                return source_access
            clone_group_config(source_group_id, group_id, db, user.id)
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "group_clone",
                f"从群 {source_group_id} 复制群管配置",
                {"source_group_id": source_group_id},
            )
            _flash(
                request,
                f"已从群 {source_group_id} 复制群管配置，等待 Windows 同步",
                "success",
            )
        except (PortalError, ValueError) as exc:
            db.rollback()
            _flash(request, str(exc) or "群管配置复制失败", "error")
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to clone group configuration group_id=%s request_id=%s",
                group_id,
                getattr(request.state, "request_id", ""),
            )
            _flash(request, "群管配置复制失败，请稍后重试。", "error")
        return _redirect(_group_path(user, group_id, "#clone-config"))

    @app.post("/user/groups/{group_id}/sync-refresh")
    @app.post("/admin/groups/{group_id}/sync-refresh")
    async def request_group_sync_refresh(
        group_id: str, request: Request, db: Session = Depends(get_db)
    ):
        """Persist a pull-only refresh request for one Windows-owned group.

        The web portal must never attempt to open a connection back to the
        customer's Windows computer.  Instead, the next authenticated
        Windows heartbeat receives this durable hint and uploads the current
        local projection for this group.
        """

        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id)
        if isinstance(access, RedirectResponse):
            return access
        await _validated_form(request)

        if settings.data_mode != "remote":
            _flash(request, "当前网页与本地插件直连，无需请求远程同步。", "info")
            return _redirect(_group_path(user, group_id, "#sync-flow-title"))

        request_meta_ip = request.headers.get("x-forwarded-for", "")
        if request_meta_ip:
            request_meta_ip = request_meta_ip.split(",", 1)[0].strip()
        elif request.client is not None:
            request_meta_ip = request.client.host or ""
        try:
            result = await run_in_threadpool(
                _process_group_refresh_request,
                group_id,
                int(user.id),
                request_meta_ip,
                request.headers.get("user-agent", ""),
            )
        except SQLAlchemyError:
            # A short MySQL lock/pool failure should be visible as a retryable
            # flash on the same group page, not as a blank reverse-proxy 502.
            # The durable request was not committed in this case; the user
            # can press the button again after the current heartbeat releases
            # its lock.
            logger.warning(
                "Unable to queue group sync refresh group_id=%s request_id=%s",
                group_id,
                getattr(request.state, "request_id", ""),
                exc_info=True,
            )
            if "application/json" in request.headers.get("accept", ""):
                return JSONResponse({"detail": "数据库繁忙，请稍后重试。"}, status_code=503, headers={"Retry-After": "5"})
            _flash(
                request,
                "当前同步请求暂时遇到数据库锁或连接繁忙，请稍后点击刷新状态后重试。",
                "warning",
            )
            return _redirect(_group_path(user, group_id, "#sync-flow-title"))
        if "application/json" in request.headers.get("accept", ""):
            return JSONResponse({"status": "ok", "message": "已登记上传请求，等待 Windows 下次同步", "status_url": _group_path(user, group_id, "/sync-status")})
        if bool(result.get("already_pending")):
            _flash(
                request,
                "已重新通知在线 Windows 上传配置。",
                "info",
            )
        else:
            requested = int(result.get("requested", 0) or 0)
            _flash(
                request,
                (
                    "已请求 Windows 机器人补传本群配置；电脑联网后会自动完成。"
                    if requested
                    else "本群补传请求已登记，等待 Windows 电脑联网。"
                ),
                "success",
            )
        return _redirect(_group_path(user, group_id, "#sync-flow-title"))

    @app.get("/user/groups/{group_id}/sync-status")
    @app.get("/admin/groups/{group_id}/sync-status")
    def group_sync_status(
        group_id: str, request: Request, db: Session = Depends(get_db)
    ):
        """Return a small no-store status snapshot for the group page.

        This endpoint is read-only.  It lets the browser notice the next
        Windows heartbeat after a durable refresh request without reloading a
        page that may contain an unsaved feature draft.  It never asks Windows
        to connect and never changes the queued refresh flag.
        """

        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, rcon=True)
        if isinstance(access, RedirectResponse):
            return access

        if settings.data_mode == "remote":
            snapshot = remote_store.get_sync_snapshot(db, group_id)
            try:
                offline_after_seconds = Settings.from_env().offline_after_seconds
            except Exception:
                offline_after_seconds = 180
            client_last_seen_at = get_execution_client_last_seen(
                db, getattr(snapshot, "client_id", "")
            )
            sync = _safe_sync_state(
                snapshot, offline_after_seconds, client_last_seen_at,
                client_states=remote_store.list_sync_client_states(db, [str(group_id)]).get(str(group_id), []),
                client_liveness=get_execution_client_liveness_map(db),
            )
        else:
            sync = {
                "online": True,
                "pending": False,
                "status": "local",
                "connection_state": "local",
                "badge": "本地模式",
                "text": "网页直接读取本地配置",
                "display_text": "网页直接读取本地配置",
                "detail": "当前不需要 Windows 远程心跳。",
                "revision": 0,
                "applied_revision": 0,
                "last_seen_text": "本地配置可用",
                "saved_at": "",
                "saved_by": 0,
                "refresh_requested": False,
            }

        # ``sync_state`` also contains a datetime object for internal callers;
        # expose only the stable template fields so this endpoint remains JSON
        # serializable across old and new portal schemas.
        public_sync = {key: sync.get(key) for key in SYNC_STATUS_PUBLIC_FIELDS}
        return JSONResponse(
            {
                "group_id": str(group_id),
                "sync": public_sync,
                "server_time": utcnow().isoformat(timespec="seconds"),
            },
            headers={"Cache-Control": "private, no-store"},
        )

    @app.get("/user/groups/{group_id}/runtime-status")
    @app.get("/admin/groups/{group_id}/runtime-status")
    def group_runtime_status(
        group_id: str,
        request: Request,
        version: str = "",
        db: Session = Depends(get_db),
    ):
        """Return Windows runtime data for in-place browser updates.

        ``version`` is the last ``runtime_updated_at`` seen by the browser.
        Returning a small unchanged response avoids reloading the page or
        transferring a large member directory when nothing changed.
        """

        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, rcon=True)
        if isinstance(access, RedirectResponse):
            return access

        snapshot = None
        if settings.data_mode == "remote":
            updated_at = remote_store.get_runtime_updated_at(db, group_id)
            raw_runtime = None
        else:
            try:
                view = get_group_view(group_id, db, include_members=False)
                runtime = view.get("runtime_panels", {}) if isinstance(view, dict) else {}
            except Exception:
                db.rollback()
                logger.exception("Unable to load local runtime status group_id=%s", group_id)
                runtime = {}
            updated_at = None
            raw_runtime = runtime

        runtime_version = ""
        if updated_at is not None:
            try:
                # Several group messages may arrive during the same second.
                # A seconds-only marker made the browser miss the later writes
                # and left the detail panel behind the visible message count.
                # This is an opaque polling token, so microseconds are safe.
                runtime_version = updated_at.isoformat(timespec="microseconds")
            except AttributeError:
                runtime_version = str(updated_at)[:64]
        if version and runtime_version and version == runtime_version:
            return JSONResponse(
                {"group_id": str(group_id), "unchanged": True, "version": runtime_version},
                headers={"Cache-Control": "private, no-store"},
            )
        if settings.data_mode == "remote":
            raw_runtime = remote_store.get_runtime_json(db, group_id)
        runtime = _normalize_runtime_panels(raw_runtime, include_members=False)
        runtime = _filter_runtime_access(
            runtime,
            rcon=user.is_admin or has_group_rcon_access(group_id, db),
            group=user.is_admin or access.role != "rcon",
        )
        return JSONResponse(
            {
                "group_id": str(group_id),
                "unchanged": False,
                "version": runtime_version,
                "runtime": runtime,
                "server_time": utcnow().isoformat(timespec="seconds"),
            },
            headers={"Cache-Control": "private, no-store"},
        )

    @app.get("/user/groups/{group_id}/members")
    @app.get("/admin/groups/{group_id}/members")
    def group_member_directory(
        group_id: str,
        request: Request,
        db: Session = Depends(get_db),
    ):
        """Return the member directory only when the members panel is opened."""

        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id)
        if isinstance(access, RedirectResponse):
            return access
        try:
            panel = get_group_member_directory(group_id, db)
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to load member directory group_id=%s request_id=%s",
                group_id,
                getattr(request.state, "request_id", ""),
            )
            panel = {"available": False, "count": 0, "valid_count": 0, "members": []}
        return JSONResponse(
            {"group_id": str(group_id), "members": panel},
            headers={"Cache-Control": "private, no-store"},
        )

    @app.get("/user/groups/{group_id}/messages/media/{event_id}/{index}")
    @app.get("/admin/groups/{group_id}/messages/media/{event_id}/{index}")
    def group_message_image(
        group_id: str,
        event_id: int,
        index: int,
        request: Request,
        db: Annotated[Session, Depends(get_db)],
    ):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id)
        if isinstance(access, RedirectResponse):
            return access
        data = remote_store.get_message_preview(db, group_id, event_id, index)
        header, _, encoded = data.partition(",")
        match = re.fullmatch(r"data:(image/(?:png|jpeg|webp|gif|bmp));base64", header)
        if not match or not encoded or len(data) > 700000:
            return Response(status_code=404)
        try:
            image = base64.b64decode(encoded, validate=True)
        except ValueError:
            return Response(status_code=404)
        return Response(
            image,
            media_type=match.group(1),
            headers={"Cache-Control": "private, no-store"},
        )

    @app.get("/user/groups/{group_id}/messages")
    @app.get("/admin/groups/{group_id}/messages")
    def group_message_timeline(
        group_id: str,
        request: Request,
        limit: int = 5000,
        db: Session = Depends(get_db),
    ):
        """Return the retained QQ-like group timeline without a page reload."""

        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id)
        if isinstance(access, RedirectResponse):
            return access
        try:
            row_limit = max(1, min(10_000, int(limit)))
        except (TypeError, ValueError, OverflowError):
            row_limit = 5_000
        if settings.data_mode == "remote":
            records = remote_store.list_group_message_history(
                db, str(group_id), None, limit=row_limit
            )
        else:
            try:
                view = get_group_view(group_id, db, include_members=False)
                raw_runtime = view.get("runtime_panels", {}) if isinstance(view, dict) else {}
                raw_cache = raw_runtime.get("message_cache", {}) if isinstance(raw_runtime, dict) else {}
                raw_rows = raw_cache.get("records", []) if isinstance(raw_cache, dict) else []
                records = [dict(row) for row in raw_rows if isinstance(row, dict)]
            except Exception:
                db.rollback()
                logger.warning("Unable to load group message timeline group_id=%s", group_id, exc_info=True)
                records = []
        normalized = _normalize_runtime_panels(
            {"message_cache": {"available": True, "records": records}}
        )
        rows = normalized.get("message_cache", {}).get("records", [])
        return JSONResponse(
            {
                "group_id": str(group_id),
                "count": len(rows),
                "records": rows,
                "retained_only": True,
            },
            headers={"Cache-Control": "private, no-store"},
        )

    @app.get("/user/groups/{group_id}/members/{member_id}/messages")
    @app.get("/admin/groups/{group_id}/members/{member_id}/messages")
    def group_member_message_history(
        group_id: str,
        member_id: str,
        request: Request,
        db: Session = Depends(get_db),
    ):
        """Return complete retained history for the selected QQ member."""

        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id)
        if isinstance(access, RedirectResponse):
            return access
        normalized_member = str(member_id or "").strip()
        if not re.fullmatch(r"\d{5,20}", normalized_member):
            return JSONResponse({"detail": "成员 QQ 号格式无效"}, status_code=400)
        replay: dict[str, object] = {}
        if settings.data_mode == "remote":
            records = remote_store.list_group_message_history(
                db, str(group_id), normalized_member
            )
            # Keep the same request alive while the detail drawer polls.  A
            # Windows heartbeat can arrive after the first browser request;
            # dropping the flag on the next poll made the UI stop waiting
            # before the local cache replay had a chance to run.
            replay = remote_store.request_group_message_history_replay(
                db,
                str(group_id),
                normalized_member,
                available_count=len(records),
            )
            if bool(replay.get("requested")):
                db.commit()
        else:
            try:
                view = get_group_view(group_id, db, include_members=False)
                raw_runtime = view.get("runtime_panels", {}) if isinstance(view, dict) else {}
                raw_cache = raw_runtime.get("message_cache", {}) if isinstance(raw_runtime, dict) else {}
                raw_rows = raw_cache.get("records", []) if isinstance(raw_cache, dict) else []
                records = [
                    row for row in raw_rows
                    if isinstance(row, dict) and str(row.get("user_id", "")).strip() == normalized_member
                ]
            except Exception:
                db.rollback()
                logger.warning(
                    "Unable to load local member message history group_id=%s user_id=%s",
                    group_id,
                    normalized_member,
                    exc_info=True,
                )
                records = []
        normalized = _normalize_runtime_panels(
            {"message_cache": {"available": True, "records": records}}
        )
        rows = normalized.get("message_cache", {}).get("records", [])
        return JSONResponse(
            {
                "group_id": str(group_id),
                "user_id": normalized_member,
                "count": len(rows),
                "records": rows,
                "sync_pending": bool(replay.get("requested", False)),
                "expected_count": int(replay.get("expected_count", len(rows)) or len(rows)),
            },
            headers={"Cache-Control": "private, no-store"},
        )

    @app.post("/user/groups/{group_id}/power")
    @app.post("/admin/groups/{group_id}/power")
    async def group_power(group_id: str, request: Request, db: Session = Depends(get_db)):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        powered_on = str(form.get("power", "")) == "on"
        try:
            set_power(group_id, powered_on, db, user.id)
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "power",
                "网页开机" if powered_on else "网页关机",
                {"power_status": "on" if powered_on else "off"},
            )
            _flash(request, "已开机" if powered_on else "已关机", "success")
        except (PortalError, ValueError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to change group power group_id=%s request_id=%s",
                group_id,
                getattr(request.state, "request_id", ""),
            )
            _flash(request, "分群开关机操作失败，请检查网页数据库和 Windows 同步日志。", "error")
        return _redirect(_group_path(user, group_id))



    @app.post("/user/groups/{group_id}/commands")
    @app.post("/admin/groups/{group_id}/commands")
    async def update_group_command(
        group_id: str,
        request: Request,
        db: Session = Depends(get_db),
    ):
        """Save one command name without exposing or rewriting feature settings."""
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        feature_key = str(form.get("feature_key", "") or "").strip()
        command_key = str(form.get("command_key", "") or "").strip()
        command_kind = str(form.get("command_kind", "field") or "field").strip()
        try:
            spec = FEATURE_BY_KEY.get(feature_key)
            if spec is None:
                raise PortalError("未知功能模块")
            current = get_feature_values(group_id, feature_key, db=db, for_update=True)
            values = {
                field.key: current.get(field.key, field.default)
                for field in spec.fields
            }
            if command_kind == "game":
                try:
                    command_index = int(str(form.get("command_index", "-1")))
                except (TypeError, ValueError):
                    raise PortalError("游戏指令编号无效") from None
                commands = deepcopy(values.get("commands", []))
                if not isinstance(commands, list) or not 0 <= command_index < len(commands):
                    raise PortalError("未找到该游戏指令，可能已被其他页面修改")
                trigger = str(form.get("value", "") or "").strip().lstrip("#")
                if not trigger or any(character.isspace() for character in trigger):
                    raise PortalError("游戏指令名称不能为空且不能包含空格")
                command = commands[command_index]
                if not isinstance(command, dict):
                    raise PortalError("游戏指令格式无效")
                command["trigger"] = trigger
                values["commands"] = commands
            elif command_kind in {"signin_profile", "lottery_campaign"}:
                collection_key = (
                    "signin_profiles"
                    if command_kind == "signin_profile"
                    else "campaigns"
                )
                target_id = str(form.get("target_id", "") or "").strip()
                collection = deepcopy(values.get(collection_key, []))
                if not isinstance(collection, list):
                    raise PortalError("指令列表格式无效")
                target = next(
                    (
                        item for item in collection
                        if isinstance(item, dict)
                        and str(item.get("id", "") or "").strip() == target_id
                    ),
                    None,
                )
                if target is None:
                    raise PortalError("未找到该指令方案，可能已被其他页面修改")
                command = str(form.get("value", "") or "").strip().lstrip("/")
                if not command or any(character.isspace() for character in command):
                    raise PortalError("指令名称不能为空且不能包含空格")
                target["command" if command_kind == "signin_profile" else "keyword"] = command
                values[collection_key] = collection
            else:
                allowed_command_keys = {
                    "signin_command", "bind_command",
                    "keyword_command", "online_command",
                    "time_command", "like_command", "music_command", "video_command",
                    "dice_command", "rps_command", "random_command", "coin_command",
                    "fortune_command", "luck_command", "answer_command", "keyword",
                    "help_command",
                }
                field = next(
                    (candidate for candidate in spec.fields if candidate.key == command_key),
                    None,
                )
                if field is None or command_key not in allowed_command_keys:
                    raise PortalError("该功能没有可编辑的指令名称")
                values[command_key] = parse_field_value(
                    field, form.get("value"), True
                )
            apply_feature_values(group_id, feature_key, values, db, user.id)
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "feature_update",
                f"更新{spec.label}指令名称",
                {
                    "feature": feature_key,
                    "command": command_key or command_kind,
                },
            )
            _flash(request, "指令名称已保存，等待 Windows 同步", "success")
        except (PortalError, ValueError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to update group command group_id=%s feature_key=%s request_id=%s",
                group_id,
                feature_key,
                getattr(request.state, "request_id", ""),
            )
            _flash(request, "指令名称保存失败，请稍后重试。", "error")
        return _redirect(_group_path(user, group_id, f"#command-editor-{quote(feature_key)}"))

    @app.post("/user/groups/{group_id}/features/{feature_key}")
    @app.post("/admin/groups/{group_id}/features/{feature_key}")
    async def update_feature(
        group_id: str,
        feature_key: str,
        request: Request,
        db: Session = Depends(get_db),
    ):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        spec = FEATURE_BY_KEY.get(feature_key)
        if spec is None:
            raise PortalError("未知功能模块")
        wants_json = request.headers.get("accept", "").startswith("application/json")
        validation_field = ""
        stats_section = form.get("stats_section") if feature_key == "stats" else None
        binding_only = stats_section == "steam-binding"
        is_rcon = feature_key in {"rcon", "bunker_calculator", "gift_stock"} or binding_only
        access = _owned_group_or_redirect(request, db, user, group_id, True, rcon=is_rcon)
        if isinstance(access, RedirectResponse):
            return access
        saved_product = ""
        gift_import_result = {}
        try:
            # Entertainment is rendered as several independent panels.  Each
            # panel submits only its own controls; merge those controls with
            # the current feature before validation so saving dice settings
            # cannot reset music, likes, or another panel.
            section = str(form.get("entertainment_section", "") or "").strip()
            entertainment_groups = {
                "overview": {"enabled", "cooldown"},
                "time": {"time_enabled", "time_command"},
                "dice": {"dice_enabled", "dice_command", "max_sides"},
                "rps": {"rps_enabled", "rps_command"},
                "random": {"random_enabled", "random_command", "max_options"},
                "coin": {"coin_enabled", "coin_command"},
                "fortune": {"fortune_enabled", "fortune_command"},
                "luck": {"luck_enabled", "luck_command"},
                "answer": {"answer_enabled", "answer_command"},
                "like": {"like_enabled", "like_command", "like_daily_limit"},
                "music": {"music_enabled", "music_sources", "music_default_source", "music_command", "music_selection_timeout"},
                "video": {"video_enabled", "video_command"},
            }
            partial_entertainment = feature_key == "entertainment" and section in entertainment_groups
            named_plan = feature_key == "rcon" and form.get("rcon_section") == "plan"
            game_signin_only = named_plan or (feature_key == "rcon" and form.get("rcon_section") == "signin")
            if stats_section == "gift-reward" or (feature_key == "gift_stock" and "product_action" not in form):
                raise ValueError("旧版签到卡池已移除，请刷新礼品卡管理页后添加商品。")
            if feature_key == "gift_stock":
                from .gift_stock import FORM_FIELDS
                values = {key: str(form.get(key, "")) for key in FORM_FIELDS}
                if values["product_action"] == "delete_cards":
                    from .gift_stock import INVENTORY_PAGE_SIZE
                    entries = form.getlist("selected_card")
                    if not 1 <= len(entries) <= INVENTORY_PAGE_SIZE:
                        raise ValueError(f"请勾选 1 至 {INVENTORY_PAGE_SIZE} 张卡密。")
                    if any(not isinstance(entry, str) or len(entry) > 1024 for entry in entries):
                        raise ValueError("卡密选择无效，请重新勾选。")
                    try:
                        values["selected_cards"] = [json.loads(entry) for entry in entries]
                    except (ValueError, RecursionError):
                        raise ValueError("卡密选择无效，请重新勾选。") from None
                if len(values["card_input"]) > 64000:
                    raise ValueError("粘贴的卡密内容过长")
            elif game_signin_only:
                values = {}
                for field in spec.fields:
                    if named_plan and form.get("plan_operation") == "delete":
                        break
                    if not named_plan and field.key == "rcon_signin_command" and field.key not in form:
                        continue
                    if field.key in RCON_SIGNIN_FIELDS:
                        validation_field = field.key
                        values[field.key] = parse_field_value(field, form.get(field.key), field.key in form)
                validation_field = ""
            elif feature_key == "rcon" and "rcon_editor" in form:
                values = parse_rcon_form(form)
            elif partial_entertainment:
                # Hold the group lock until commit so a simultaneous edit
                # to another panel cannot be replaced by this form's copy.
                current = get_feature_values(group_id, feature_key, db=db, for_update=True)
                submitted = entertainment_groups[section]
                values = {}
                for field in spec.fields:
                    present = field.key in submitted
                    raw = form.getlist(field.key) if field.kind == "multichoice" else form.get(field.key)
                    if present:
                        validation_field = field.key
                        values[field.key] = parse_field_value(field, raw, field.key in form)
                        validation_field = ""
                    else:
                        values[field.key] = current.get(field.key, field.default)
            else:
                ai_added_fields = {"personas", "default_persona", "keep_alive_minutes", "connections", "default_connection", "video_sources"}
                if feature_key == "ai_reply" and "ai_speed_controls" not in form:
                    ai_added_fields.add("fast_reply")
                if feature_key == "ai_reply" and "ai_chat_controls" not in form:
                    ai_added_fields.update({"chat_enabled", "reply_probability", "group_cooldown", "chat_max_chars"})
                if feature_key == "ai_reply" and "ai_variety_controls" not in form:
                    ai_added_fields.add("avoid_repetition")
                if feature_key == "ai_reply" and "ai_game_controls" not in form:
                    ai_added_fields.update({"game_knowledge_enabled", "guide_max_chars", "knowledge_notes"})
                ai_previous = (
                    get_feature_values(group_id, feature_key, db=db, for_update=True)
                    if feature_key == "ai_reply" and any(key not in form for key in ai_added_fields)
                    else {}
                )
                bunker_previous = (
                    get_feature_values(group_id, feature_key, db=db, for_update=True)
                    if feature_key == "bunker_calculator" and "bunker_image_controls" not in form else {}
                )
                fields = spec.fields
                if feature_key == "stats":
                    fields = [
                        field for field in fields if field.key != "signin_profiles"
                        and (field.key in STEAM_BINDING_FIELDS) == binding_only
                    ]
                values = {}
                for field in fields:
                    if bunker_previous and field.key != "enabled" and field.key not in form:
                        values[field.key] = bunker_previous.get(field.key, field.default)
                        continue
                    # An older browser tab must preserve newly added settings.
                    if ai_previous and field.key in ai_added_fields and field.key not in form:
                        values[field.key] = ai_previous.get(field.key, field.default)
                        continue
                    raw = form.getlist(field.key) if field.kind == "multichoice" else form.get(field.key)
                    validation_field = field.key
                    values[field.key] = parse_field_value(field, raw, field.key in form)
                    validation_field = ""
            if feature_key == "gift_stock":
                uploads = [
                    upload
                    for upload in form.getlist("card_file")
                    if getattr(upload, "filename", "")
                ]
                if uploads:
                    if values["product_action"] not in ("save", "upload", "create"):
                        raise ValueError("请在「添加商品」或「商品补货」窗口导入卡密")
                    validation_field = "card_file"
                    uploaded_cards = []
                    uploaded_bytes = 0
                    for upload in uploads:
                        data = await upload.read(64001)
                        uploaded_bytes += len(data)
                        if uploaded_bytes > 64000:
                            raise ValueError("卡密文件合计最多 64 KB，请分批导入。")
                        try:
                            uploaded_cards.append(data.decode("utf-8-sig"))
                        except UnicodeDecodeError:
                            raise ValueError("请将卡密文件保存为 UTF-8 纯文本后重新上传。") from None
                    values["card_input"] = "\n".join(filter(None, [values["card_input"], *uploaded_cards]))
                    if not values["card_input"].strip():
                        raise ValueError("上传的文件没有卡密，请检查文件内容。")
            if feature_key == "ai_reply":
                validation_field = "knowledge_notes"
                custom_references(values.get("knowledge_notes", ""))
                validation_field = "base_url"
                values["base_url"] = api_identity(values)[1]
                validation_field = "personas"
                values = validate_persona_settings(values)
                if values.get("enabled"):
                    validation_field = "model"
                    effective = resolve_connection(values)
                    validate_model_name(effective.get("model"), effective.get("api_type", "ollama"))
                validation_field = ""
            if feature_key == "bunker_calculator":
                validation_field = "base_url"
                values["base_url"] = api_identity(values)[1]
                if values.get("image_enabled", True):
                    validation_field = "model"
                    values["model"] = validate_model_name(values.get("model"), values.get("api_type", "ollama"))
                validation_field = ""
            if feature_key == "rcon" and not game_signin_only and form.get("test_connection") == "1":
                from .sync_projection import project_group_config
                try:
                    from scum.rcon import Channel, RconError
                except ImportError:
                    from ..scum.rcon import Channel, RconError
                config = (remote_store.get_config(db, group_id) if remote_data_mode()
                          else group_config_module().get_group_config(group_id))
                previous = project_group_config(config)["features"].get("rcon", {})
                probe = rcon_probe(values, previous)
                if not all(probe.get(key) for key in ("rcon_ip", "rcon_port", "api_key")):
                    raise PortalError("请填写服务器 IP、端口和 API Key。地址或协议变更后需重新填写密钥。")
                probe["enabled"] = True
                try:
                    clock = await Channel(probe).request("/game-time")
                    value = str(clock.get("timeText", ""))
                    if not re.fullmatch(r"(?:[01][0-9]|2[0-3]):[0-5][0-9]", value):
                        raise PortalError("游戏时间响应格式异常")
                except RconError as exc:
                    errors = {"unauthorized": "密钥验证失败，请核对端口和 API Key",
                              "server_not_bound": "服务器尚未绑定",
                              "server_not_ready": "服务器尚未就绪",
                              "stale_data": "服务器采样已过期，请检查服务器时钟和代理缓存",
                              "game_time_unavailable": "游戏时间暂不可用"}
                    raise PortalError(errors.get(str(exc), "通联失败，请检查服务器地址、协议及网络")) from None
                return JSONResponse({"status": "ok", "detail": f"通联成功 · 游戏时间 {value} · 当前测试未保存设置"})
            if named_plan:
                apply_game_signin_plan(
                    group_id, form.get("plan_operation", ""), form.get("plan_id", ""),
                    form.get("plan_name", ""), values, db, user.id,
                )
            else:
                saved_config = apply_feature_values(group_id, feature_key, values, db, user.id, gift_import_result=gift_import_result)
            inventory_html = None
            if (feature_key == "gift_stock" and values["product_action"] in ("delete_card", "delete_cards")
                    and wants_json and request.headers.get("X-Gift-Inventory") == "1"):
                group_path = _group_path(user, group_id)
                inventory = _gift_inventory_context(request, group_id, saved_config["features"]["gift_stock"], db,
                                                    can_view=True, can_edit=True, page_path=group_path)
                inventory_html = templates.get_template("_gift_inventory.html").render(
                    **inventory, products=inventory["gift_products"], endpoint=group_path + "/features/gift_stock",
                    csrf_token=ensure_csrf_token(request.session), can_edit=True,
                )
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "feature_update",
                f"更新{spec.label}配置",
                {feature_key: {"action": values["product_action"]} if feature_key == "gift_stock" else redact_ai_settings(values) if feature_key in {"ai_reply", "bunker_calculator", "rcon"} else values},
            )
            notice = "SteamID 绑定设置已保存" if binding_only else f"{spec.label}配置已保存"
            if game_signin_only:
                notice = "游戏签到方案已删除" if named_plan and form.get("plan_operation") == "delete" else "游戏签到方案已保存"
            if feature_key == "gift_stock":
                saved_product = values["product_name"].strip()
                action = values["product_action"]
                if action == "delete_product":
                    notice = f"已删除商品「{saved_product}」及其库存。"
                elif action == "delete_cards":
                    notice = f"已删除所选的 {len(values['selected_cards'])} 张卡密。"
                elif action == "delete_card":
                    notice = f"已从「{saved_product}」库存删除这张卡密。"
                elif action in ("card_listing", "product_listing", "remove"):
                    state = "上架" if action != "remove" and values["listing"] == "on" else "下架"
                    target = f"「{saved_product}」的这张卡密" if action == "card_listing" else f"商品「{saved_product}」"
                    notice = f"{target}已{state}。"
                elif action in ("create", "upload"):
                    notice = f"已添加商品「{saved_product}」。" if action == "create" else f"「{saved_product}」补货完成。"
                    if gift_import_result:
                        notice += f"新增 {gift_import_result['added']} 张，跳过重复 {gift_import_result['skipped']} 张。"
                else:
                    notice = f"已保存「{saved_product}」的修改。"
            if inventory_html is not None:
                return JSONResponse({"status": "ok", "detail": notice, "inventory": inventory_html},
                                    headers={"Cache-Control": "private, no-store"})
            _flash(request, notice, "success")
        except PortalError as exc:
            db.rollback()
            if wants_json:
                return JSONResponse({"status": "error", "detail": str(exc), "field": validation_field}, status_code=400)
            _flash(request, str(exc), "error")
        except ValueError as exc:
            db.rollback()
            if wants_json:
                return JSONResponse({"status": "error", "detail": str(exc), "field": validation_field}, status_code=422)
            _flash(request, str(exc), "error")
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to save group feature group_id=%s feature_key=%s request_id=%s",
                group_id,
                feature_key,
                getattr(request.state, "request_id", ""),
            )
            if wants_json:
                return JSONResponse({"status": "error", "detail": "分群配置未保存，请稍后重试。"}, status_code=503)
            _flash(request, "分群配置未保存，请稍后重试。", "error")
        redirect_section = f"#feature-{quote(feature_key)}"
        if feature_key == "gift_stock" and form.get("product_action") in ("card", "card_listing", "delete_card", "delete_cards"):
            params = {}
            if form.get("return_shelf") in ("on", "off"):
                params["gift_shelf"] = form["return_shelf"]
            if parse_page(form.get("return_page")) > 1:
                params["gift_page"] = parse_page(form["return_page"])
            if form.get("return_product"):
                params["gift_product"] = str(form["return_product"])[:48]
            if params:
                redirect_section = f"?{urlencode(params)}{redirect_section}"
        elif saved_product and values["product_action"] != "delete_product":
            redirect_section = f"?gift_product={quote(saved_product, safe='')}{redirect_section}"
        elif game_signin_only:
            redirect_section = "#rcon-signin"
        elif binding_only:
            redirect_section = "#steam-binding"
        elif partial_entertainment and section != "overview":
            redirect_section = f"#entertainment-{quote(section)}"
        if wants_json:
            return JSONResponse({"status": "ok", "redirect": _group_path(user, group_id, redirect_section)})
        return _redirect(_group_path(user, group_id, redirect_section))

    @app.post("/user/groups/{group_id}/bunker-calculator/calculate")
    @app.post("/admin/groups/{group_id}/bunker-calculator/calculate")
    async def calculate_bunker(group_id: str, request: Request, db: Session = Depends(get_db)):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True, rcon=True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        try:
            try:
                from bunker_calculator import solve_panel
            except ImportError:
                from ..bunker_calculator import solve_panel
            rows = json.loads(str(form.get("rows", "[]")))
            return JSONResponse(solve_panel(form.get("initial", ""), form.get("target_a", ""), form.get("target_b", ""), rows))
        except ValueError as exc:
            return JSONResponse({"detail": str(exc)}, status_code=422)

    @app.post("/user/groups/{group_id}/ai-sources/inspect")
    @app.post("/admin/groups/{group_id}/ai-sources/inspect")
    async def inspect_ai_video(group_id: str, request: Request, db: Session = Depends(get_db)):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        from .ai_source_import import inspect_source
        db.rollback()
        try:
            result = await asyncio.wait_for(inspect_source(form.get("url", "")), timeout=15)
            return JSONResponse(result)
        except (ValueError, TimeoutError) as exc:
            return JSONResponse({"detail": str(exc) or "读取超时，请手动填写视频要点。"}, status_code=422)

    @app.post("/user/groups/{group_id}/member-action")
    @app.post("/admin/groups/{group_id}/member-action")
    async def queue_group_member_action(
        group_id: str, request: Request, db: Session = Depends(get_db)
    ):
        """Queue one bounded member operation for the Windows execution client."""
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        reset_anchor = "#rcon-signin-records" if form.get("return_section") == "rcon-signin-records" else "#signin-records"
        action = str(form.get("action", "")).strip().lower()
        is_rcon = action in {"unbind_steam_id", "unbind_steam_binding"} or (
            action == "reset_signin_mirror" and (
                reset_anchor == "#rcon-signin-records" or str(form.get("profile_id", "")).strip().startswith("~rcon")
            )
        )
        access = _owned_group_or_redirect(request, db, user, group_id, True, rcon=is_rcon)
        if isinstance(access, RedirectResponse):
            return access
        allowed = {
            "refresh_members",
            "mute_member",
            "unmute_member",
            "kick_member",
            "blacklist_member",
            "unblacklist_member",
            "delete_blacklist_record",
            "unblacklist_global",
            "add_global_blacklist",
            "remove_global_blacklist",
            "unbind_steam_id",
            "unbind_steam_binding",
            "reset_signin_mirror",
            "set_member_content",
        }
        try:
            if action not in allowed:
                raise PortalError("未知群成员操作")
            if action in {"add_global_blacklist", "remove_global_blacklist"} and not user.is_admin:
                raise PortalError("全局黑名单操作仅限后台管理员")
            raw_user_ids = []
            getlist = getattr(form, "getlist", None)
            if callable(getlist):
                raw_user_ids.extend(getlist("user_id"))
                raw_user_ids.extend(getlist("user_ids"))
            if not raw_user_ids:
                raw_user_ids.append(form.get("user_id", ""))
            user_ids: list[str] = []
            for raw_user_id in raw_user_ids:
                normalized_user_id = str(raw_user_id or "").strip()
                if not normalized_user_id or normalized_user_id in user_ids:
                    continue
                if not normalized_user_id.isdigit() or not 5 <= len(normalized_user_id) <= 20:
                    raise PortalError("请选择有效的群成员")
                user_ids.append(normalized_user_id)
            if action != "refresh_members" and not user_ids:
                raise PortalError("请选择至少一名群成员")
            if action == "add_global_blacklist" and len(user_ids) != 1:
                raise PortalError("添加全局黑名单每次只能选择一名用户")
            if len(user_ids) > 200:
                raise PortalError("单次最多选择 200 名成员")
            try:
                duration = max(0, min(2592000, int(form.get("duration", 0) or 0)))
            except (TypeError, ValueError, OverflowError):
                raise PortalError("禁言时长必须是 0-2592000 秒")
            content = str(form.get("content", "")).replace("\r", " ").replace("\n", " ").strip()[:60]
            if action == "set_member_content" and not content:
                raise PortalError("群名片不能为空")
            global_reason = str(form.get("reason", "")).replace("\r", " ").replace("\n", " ").strip()[:240]
            global_ban_type = str(form.get("ban_type", "permanent") or "permanent").strip().lower()
            if global_ban_type not in {"permanent", "temporary"}:
                raise PortalError("全局黑名单类型无效")
            if action == "add_global_blacklist" and global_ban_type == "temporary" and duration <= 0:
                raise PortalError("临时全局黑名单必须设置有效时长")
            request_id = uuid4().hex
            item = {
                "action": action,
                "request_id": request_id,
                "created_at": int(unix_time()),
            }
            if action == "unbind_steam_binding":
                steam = str(form.get("expected_steam_id", "")).strip()
                if len(user_ids) != 1 or not re.fullmatch(r"[0-9]{17}", steam):
                    raise PortalError("请选择本群的一条有效绑定记录。")
                item["expected_steam_id"] = steam
                if settings.data_mode != "remote":
                    from .services import _plugin_module
                    result = _plugin_module("qqadmin.steam_signin").unbind_steam_id(
                        group_id, user_ids[0], expected_steam_id=steam
                    )
                    notice = "已删除本群绑定。" if result["success"] else result["message"]
                    _snapshot_and_log(request, db, user, group_id, action, notice, {"user_id": user_ids[0]})
                    _flash(request, notice, "success" if result["success"] else "error")
                    return _redirect(_group_path(user, group_id, "#steam-bindings"))
            if user_ids:
                item["user_id"] = user_ids[0]
                if len(user_ids) > 1:
                    item["user_ids"] = user_ids
            if action in {"mute_member", "unmute_member"}:
                # OneBot uses duration=0 as the unmute operation. Never carry
                # the form's mute-duration default into an unmute request.
                item["duration"] = 0 if action == "unmute_member" else duration
            if action == "add_global_blacklist":
                item["reason"] = global_reason
                item["ban_type"] = global_ban_type
                item["duration"] = duration if global_ban_type == "temporary" else 0
            if content:
                item["content"] = content
            if action == "reset_signin_mirror":
                if len(user_ids) != 1 or len(raw_user_ids) != 1:
                    raise PortalError("每次只能重置一名玩家的一条签到记录。")
                stats = get_group_view(group_id, db, include_members=False)["stats_summary"]
                keys = ("sign_date", "profile_id", "record_id")
                selected = {key: str(form.get(key, "")).strip() for key in keys}
                if not stats.get("signin_records_reported") or not selected["record_id"] or not any(
                    row.get("user_id") == user_ids[0]
                    and _is_game_signin(row) == is_rcon
                    and all(row.get(key) == selected[key] for key in keys)
                    for row in stats.get("signin_records", [])
                ):
                    raise PortalError("签到记录已变更或主执行端离线，请刷新后重试。")
                item.update(selected, operator_id=f"web:{user.id}", remove_reward=form.get("keep_reward") != "1")
                if is_rcon:
                    item["backend"] = "rcon"
                if settings.data_mode != "remote":
                    from .services import _plugin_module

                    result = _plugin_module("qqadmin.stats").reset_signin_with_log(
                        group_id, item["operator_id"], user_ids[0], **selected,
                        remove_reward=item["remove_reward"], allow_rcon=is_rcon,
                    )
                    _snapshot_and_log(request, db, user, group_id, "reset_signin", result["message"], item)
                    _flash(request, result["message"], "success" if result["success"] else "error")
                    return _redirect(_group_path(user, group_id, _signin_return_suffix(form, reset_anchor)))
            if settings.data_mode != "remote":
                raise PortalError("成员网页操作需要 Linux 远程同步模式")

            def mutate(config):
                actions = config.get("portal_actions", [])
                actions = list(actions) if isinstance(actions, list) else []
                actions = [entry for entry in actions if isinstance(entry, dict) and str(entry.get("request_id", "")) != request_id]
                if action == "reset_signin_mirror":
                    # Retire a failed request before sending a new one for the
                    # same record, including after the execution client restarts.
                    failed = stats.get("reset_errors", {})
                    actions = [
                        entry for entry in actions
                        if entry.get("action") != action
                        or _signin_identity(entry) != _signin_identity(item)
                        or entry.get("request_id") not in failed
                    ]
                    if any(
                        entry.get("action") == action
                        and _signin_identity(entry) == _signin_identity(item)
                        and abs(item["created_at"] - int(entry.get("created_at", 0))) <= 900
                        for entry in actions
                    ):
                        raise PortalError("该记录的重置已提交，请等待执行端同步。")
                actions.append(item)
                # One batch action carries all selected IDs, so keep enough
                # room for several requests without splitting one selection
                # across multiple sync revisions.
                config["portal_actions"] = actions[-32:]
                return config

            remote_store.mutate_web_config(db, group_id, user.id, mutate)
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "member_action",
                "提交签到重置" if action == "reset_signin_mirror" else f"提交群成员操作 {action}",
                {
                    **(item if action == "reset_signin_mirror" else {}),
                    "action": action,
                    "user_id": user_ids[0] if len(user_ids) == 1 else (f"{len(user_ids)}人" if user_ids else "all"),
                    "user_ids": user_ids,
                    "request_id": request_id,
                },
            )
            if action in {"unbind_steam_binding", "unbind_steam_id"}:
                _flash(request, "已提交本群解绑请求。执行端处理后会刷新绑定列表。", "success")
            elif action == "reset_signin_mirror":
                _flash(request, "已提交这笔签到的重置申请。", "success")
            else:
                _flash(request, "操作已提交，Windows 在线后会执行并刷新成员列表。", "success")
        except (PortalError, ValueError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return_section = str(form.get("return_section", "")).strip().lower()
        redirect_anchor = "#blacklist-data" if return_section == "blacklist-data" else "#member-management"
        if action in {"unbind_steam_binding", "unbind_steam_id"}:
            redirect_anchor = "#steam-bindings"
        if action == "reset_signin_mirror":
            return _redirect(_group_path(user, group_id, _signin_return_suffix(form, reset_anchor)))
        return _redirect(_group_path(user, group_id, redirect_anchor))

    @app.post("/user/groups/{group_id}/signin-profiles")
    @app.post("/admin/groups/{group_id}/signin-profiles")
    async def update_signin_profile(
        group_id: str, request: Request, db: Session = Depends(get_db)
    ):
        """Maintain one independent sign-in scheme without editing JSON."""

        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        operation_values = form.getlist("operation") if hasattr(form, "getlist") else []
        operation = str((operation_values[-1] if operation_values else form.get("operation", "")) or "").strip().lower()
        try:
            apply_signin_profile_action(
                group_id,
                operation,
                profile_id=str(form.get("profile_id", "") or "").strip(),
                name=str(form.get("name", "") or "").strip(),
                command=str(form.get("command", "") or "").strip(),
                mode=str(form.get("mode", "basic") or "basic"),
                schedule=str(form.get("schedule", "daily") or "daily"),
                enabled=(str(form.get("enabled", "") or "").lower() in {"1", "true", "on", "yes"}),
                base_reward=form.get("base_reward", ""),
                reward_3_days=form.get("reward_3_days", ""),
                reward_7_days=form.get("reward_7_days", ""),
                reward_14_days=form.get("reward_14_days", ""),
                reward_30_days=form.get("reward_30_days", ""),
                signin_message=str(form.get("signin_message", "") or ""),
                steam_reward_mode=str(form.get("steam_reward_mode", "database") or "database"),
                steam_reward_operation=str(form.get("steam_reward_operation", "execute_game_command") or "execute_game_command"),
                steam_reward_command=str(form.get("steam_reward_command", "") or ""),
                steam_reward_failure_message=str(form.get("steam_reward_failure_message", "") or ""),
                db=db,
                updated_by=user.id,
            )
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "signin_profile_update",
                {"add": "新增签到方案", "update": "更新签到方案", "delete": "删除签到方案"}.get(
                    operation, "更新签到方案"
                ),
                {"operation": operation, "profile_id": str(form.get("profile_id", ""))[:64]},
            )
            db.commit()
            _flash(request, "签到方案已保存，等待 Windows 同步", "success")
        except (PortalError, ValueError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to save sign-in profile group_id=%s request_id=%s",
                group_id,
                getattr(request.state, "request_id", ""),
            )
            _flash(request, "签到方案保存失败，请稍后重试", "error")
        return _redirect(_group_path(user, group_id, "#signin-profiles"))

    @app.post("/user/groups/{group_id}/lottery-campaigns")
    @app.post("/admin/groups/{group_id}/lottery-campaigns")
    async def update_lottery_campaign(
        group_id: str, request: Request, db: Session = Depends(get_db)
    ):
        """Maintain one named lottery activity without editing JSON."""

        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        operation_values = form.getlist("operation") if hasattr(form, "getlist") else []
        operation = str((operation_values[-1] if operation_values else form.get("operation", "")) or "").strip().lower()
        submitted_name = str(
            form.get("name", "") or form.get("campaign_name", "") or ""
        ).strip()
        try:
            apply_lottery_campaign_action(
                group_id,
                operation,
                campaign_id=str(form.get("campaign_id", "") or "").strip(),
                name=submitted_name,
                keyword=str(form.get("keyword", "") or "").strip(),
                enabled=(str(form.get("enabled", "") or "").lower() in {"1", "true", "on", "yes"}),
                max_draws_per_user=form.get("max_draws_per_user", 0),
                cooldown=form.get("cooldown", 0),
                success_message=str(form.get("success_message", "") or ""),
                empty_message=str(form.get("empty_message", "") or ""),
                db=db,
                updated_by=user.id,
            )
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "lottery_campaign_update",
                {"add": "新增抽奖活动", "update": "更新抽奖活动", "delete": "删除抽奖活动"}.get(
                    operation, "更新抽奖活动"
                ),
                {"operation": operation, "campaign_id": str(form.get("campaign_id", ""))[:64]},
            )
            db.commit()
            _flash(request, "抽奖活动已保存，等待 Windows 同步", "success")
        except (PortalError, ValueError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to save lottery campaign group_id=%s request_id=%s",
                group_id,
                getattr(request.state, "request_id", ""),
            )
            _flash(request, "抽奖活动保存失败，请稍后重试", "error")
        return _redirect(_group_path(user, group_id, "#lottery-campaigns"))

    @app.post("/user/groups/{group_id}/lottery-awards")
    @app.post("/admin/groups/{group_id}/lottery-awards")
    async def update_lottery_award(
        group_id: str,
        request: Request,
        db: Session = Depends(get_db),
    ):
        """Maintain one group's lottery award list without a JSON-only UI."""

        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        operation_values = form.getlist("operation") if hasattr(form, "getlist") else []
        operation = str((operation_values[-1] if operation_values else form.get("operation", "")) or "").strip().lower()
        try:
            result = apply_lottery_award_action(
                group_id,
                operation,
                award_id=str(form.get("award_id", "") or "").strip(),
                campaign_id=str(form.get("campaign_id", "") or "").strip(),
                name=str(form.get("name", "") or "").strip(),
                probability=form.get("probability", "0"),
                stock=form.get("stock", "0"),
                enabled=(
                    str(form.get("enabled", "") or "").lower()
                    in {"1", "true", "on", "yes"}
                ),
                db=db,
                updated_by=user.id,
            )
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "lottery_award_update",
                {"add": "新增抽奖奖项", "update": "更新抽奖奖项", "delete": "删除抽奖奖项"}.get(
                    operation, "更新抽奖奖项"
                ),
                {
                    "operation": operation,
                    "award_id": str(form.get("award_id", "") or "")[:64],
                    "award_name": str(form.get("name", "") or "")[:100],
                    "revision_configured": bool(result),
                },
            )
            db.commit()
            _flash(request, "抽奖奖项已保存，等待 Windows 同步", "success")
        except (PortalError, ValueError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to save lottery award group_id=%s request_id=%s",
                group_id,
                getattr(request.state, "request_id", ""),
            )
            _flash(request, "抽奖奖项保存失败，请稍后重试", "error")
        award_anchor = (
            "#lottery-campaigns"
            if str(form.get("campaign_id", "") or "").strip()
            else "#lottery-awards"
        )
        return _redirect(_group_path(user, group_id, award_anchor))

    @app.post("/user/groups/{group_id}/rcon-draw-pools")
    @app.post("/admin/groups/{group_id}/rcon-draw-pools")
    async def update_rcon_draw_pool(
        group_id: str, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True, rcon=True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        operation = str(form.get("operation", "") or "").strip().lower()
        try:
            apply_rcon_draw_pool_action(
                group_id,
                operation,
                pool_id=str(form.get("pool_id", "") or "").strip(),
                name=str(form.get("name", "") or "").strip(),
                command=str(form.get("command", "") or "").strip(),
                fee=form.get("fee", 0),
                daily_limit=form.get("daily_limit", 0),
                enabled=str(form.get("enabled", "") or "").lower() in {"1", "true", "on", "yes"},
                db=db,
                updated_by=user.id,
            )
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "rcon_draw_pool_update",
                {"add": "新增抽奖奖池", "update": "更新抽奖奖池", "delete": "删除抽奖奖池"}.get(operation, "更新抽奖奖池"),
                {"operation": operation, "pool_id": str(form.get("pool_id", "") or "")[:48], "pool_name": str(form.get("name", "") or "")[:60]},
            )
            db.commit()
            _flash(request, "抽奖奖池已保存，等待 Windows 同步", "success")
        except (PortalError, ValueError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        except Exception:
            db.rollback()
            logger.exception("Unable to save RCON draw pool group_id=%s request_id=%s", group_id, getattr(request.state, "request_id", ""))
            _flash(request, "抽奖奖池保存失败，请稍后重试", "error")
        return _redirect(_group_path(user, group_id, "#rcon-draw"))

    @app.post("/admin/groups/{group_id}/rcon-authorization")
    async def update_rcon_authorization(
        group_id: str, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_admin(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        authorized = str(form.get("authorized", "") or "").strip().lower() in {"1", "true", "on", "yes"}
        try:
            apply_rcon_authorization(group_id, authorized, db=db, updated_by=user.id)
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "rcon_authorization",
                "开通 RCON 独立授权" if authorized else "关闭 RCON 独立授权",
                {"authorized": authorized},
            )
            db.commit()
            notice = "本群 RCON 网页直接授权已开通" if authorized else "本群 RCON 网页直接授权已关闭"
            if not authorized and has_group_rcon_access(group_id, db):
                notice += "，已激活的 RCON 授权码仍然有效"
            _flash(request, notice, "success")
        except (PortalError, ValueError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        except Exception:
            db.rollback()
            logger.exception(
                "Unable to update RCON authorization group_id=%s request_id=%s",
                group_id,
                getattr(request.state, "request_id", ""),
            )
            _flash(request, "RCON 授权状态保存失败，请稍后重试", "error")
        return _redirect(_group_path(user, group_id, "#feature-rcon"))

    @app.post("/user/groups/{group_id}/rcon-draw-awards")
    @app.post("/admin/groups/{group_id}/rcon-draw-awards")
    async def update_rcon_draw_award(
        group_id: str, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True, rcon=True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        operation = str(form.get("operation", "") or "").strip().lower()
        try:
            apply_rcon_draw_award_action(
                group_id,
                operation,
                pool_id=str(form.get("pool_id", "") or "").strip(),
                award_id=str(form.get("award_id", "") or "").strip(),
                name=str(form.get("name", "") or "").strip(),
                kind=str(form.get("kind", "manual") or "manual").strip(),
                probability=form.get("probability", 0),
                win_limit=form.get("win_limit", 0),
                description=str(form.get("description", "") or ""),
                code_input=str(form.get("code_input", "") or ""),
                db=db,
                updated_by=user.id,
            )
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "rcon_draw_award_update",
                {"add": "新增抽奖奖品", "update": "更新抽奖奖品", "delete": "删除抽奖奖品"}.get(operation, "更新抽奖奖品"),
                {"operation": operation, "pool_id": str(form.get("pool_id", "") or "")[:48], "award_id": str(form.get("award_id", "") or "")[:48], "award_name": str(form.get("name", "") or "")[:80]},
            )
            db.commit()
            _flash(request, "抽奖奖品已保存，等待 Windows 同步", "success")
        except (PortalError, ValueError) as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        except Exception:
            db.rollback()
            logger.exception("Unable to save RCON draw award group_id=%s request_id=%s", group_id, getattr(request.state, "request_id", ""))
            _flash(request, "抽奖奖品保存失败，请稍后重试", "error")
        return _redirect(_group_path(user, group_id, "#rcon-draw"))

    @app.post("/user/groups/{group_id}/timed-messages")
    @app.post("/admin/groups/{group_id}/timed-messages")
    async def create_timed_message(
        group_id: str, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        try:
            hourly = str(form.get("hourly", "") or "").strip().lower() in {"1", "true", "on", "yes"}
            action = str(form.get("action", "message") or "message")
            cron_expr = "0 * * * *" if hourly or action == "hourly_time" else str(form.get("cron_expr", "") or "")
            task_name = str(form.get("name", "") or "").strip() or ("整点报时" if action == "hourly_time" else ("整点播报" if hourly else ""))
            result = add_timed_task(
                group_id,
                {
                    "name": task_name,
                    "cron_expr": cron_expr,
                    "run_at": form.get("run_at", ""),
                    "message": form.get("message", ""),
                    "action": action,
                    "at_all": "at_all" in form,
                },
                str(user.id),
                db,
            )
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "timed_message_add",
                "添加定时任务",
                {"task_id": result["id"]},
            )
            _flash(request, "定时任务已添加", "success")
        except PortalError as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(_group_path(user, group_id, "#timed-messages"))

    @app.post("/user/groups/{group_id}/timed-messages/{task_id}/edit")
    @app.post("/admin/groups/{group_id}/timed-messages/{task_id}/edit")
    async def update_timed_message_route(
        group_id: str, task_id: str, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        try:
            hourly = str(form.get("hourly", "") or "").strip().lower() in {
                "1", "true", "on", "yes"
            }
            action = str(form.get("action", "message") or "message")
            cron_expr = "0 * * * *" if hourly or action == "hourly_time" else str(form.get("cron_expr", "") or "")
            result = update_timed_task(
                group_id,
                task_id,
                {
                    "name": str(form.get("name", "") or "").strip(),
                    "cron_expr": cron_expr,
                    "run_at": form.get("run_at", ""),
                    "message": form.get("message", ""),
                    "action": action,
                    "at_all": "at_all" in form,
                },
                str(user.id),
                db,
            )
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "timed_message_update",
                "编辑定时任务",
                {"task_id": str(result.get("id", task_id))},
            )
            _flash(request, "定时任务已保存，等待 Windows 同步", "success")
        except PortalError as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(_group_path(user, group_id, "#timed-messages"))

    @app.post("/user/groups/{group_id}/timed-messages/{task_id}/toggle")
    @app.post("/admin/groups/{group_id}/timed-messages/{task_id}/toggle")
    async def toggle_timed_message(
        group_id: str, task_id: str, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        try:
            raw_enabled = form.get("enabled")
            desired_enabled = None
            if raw_enabled is not None:
                desired_enabled = str(raw_enabled).strip().lower() in {
                    "1",
                    "true",
                    "on",
                    "yes",
                }
            enabled = toggle_timed_task(
                group_id, task_id, db, user.id, desired_enabled
            )
            _snapshot_and_log(request, db, user, group_id, "timed_message_toggle", "切换定时任务状态", {"task_id": task_id, "enabled": enabled})
        except PortalError as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(_group_path(user, group_id, "#timed-messages"))

    @app.post("/user/groups/{group_id}/timed-messages/{task_id}/delete")
    @app.post("/admin/groups/{group_id}/timed-messages/{task_id}/delete")
    async def remove_timed_message(
        group_id: str, task_id: str, request: Request, db: Session = Depends(get_db)
    ):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        await _validated_form(request)
        try:
            delete_timed_task(group_id, task_id, db, user.id)
            _snapshot_and_log(request, db, user, group_id, "timed_message_delete", "删除定时任务", {"task_id": task_id})
            _flash(request, "定时任务已删除", "success")
        except PortalError as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(_group_path(user, group_id, "#timed-messages"))

    @app.post("/user/groups/{group_id}/replies")
    @app.post("/admin/groups/{group_id}/replies")
    async def create_reply(group_id: str, request: Request, db: Session = Depends(get_db)):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        try:
            reply_type = str(form.get("reply_type", "exact"))
            key = str(form.get("key", ""))
            image_assets = None
            if settings.data_mode == "remote":
                image_assets = await _store_reply_uploads(form, group_id, user, db)
            elif any(
                str(getattr(upload, "filename", "") or "").strip()
                for upload in (form.getlist("images") if hasattr(form, "getlist") else [])
            ):
                raise PortalError("图片自动回复需要先关联 Windows 机器人网页")
            add_auto_reply(
                group_id,
                reply_type,
                key,
                str(form.get("reply", "")),
                db,
                user.id,
                image_assets=image_assets,
                clear_images=str(form.get("clear_images", "")) == "on",
                probability=form.get("probability", 100),
                max_uses=form.get("max_uses", 0),
            )
            _snapshot_and_log(
                request,
                db,
                user,
                group_id,
                "reply_add",
                "添加或更新自动回复",
                {
                    "type": reply_type,
                    "key": key,
                    "image_count": len(image_assets or []),
                    "clear_images": str(form.get("clear_images", "")) == "on",
                    "probability": str(form.get("probability", 100))[:16],
                    "max_uses": str(form.get("max_uses", 0))[:16],
                },
            )
            _flash(request, "自动回复已保存，Windows 会在下次同步时缓存图片", "success")
        except PortalError as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(_group_path(user, group_id, "#auto-replies"))

    @app.post("/user/groups/{group_id}/replies/delete")
    @app.post("/admin/groups/{group_id}/replies/delete")
    async def remove_reply(group_id: str, request: Request, db: Session = Depends(get_db)):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        reply_type = str(form.get("reply_type", ""))
        key = str(form.get("key", ""))
        try:
            delete_auto_reply(group_id, reply_type, key, db, user.id)
            _snapshot_and_log(request, db, user, group_id, "reply_delete", "删除自动回复", {"type": reply_type, "key": key})
            _flash(request, "自动回复已删除", "success")
        except PortalError as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(_group_path(user, group_id, "#auto-replies"))

    @app.post("/user/groups/{group_id}/sub-admins")
    @app.post("/admin/groups/{group_id}/sub-admins")
    async def create_sub_admin(group_id: str, request: Request, db: Session = Depends(get_db)):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        form = await _validated_form(request)
        target = str(form.get("user_id", "")).strip()
        permissions = [str(item).strip() for item in form.getlist("permissions")]
        scope = str(form.get("permission_scope", "all"))
        access = _owned_group_or_redirect(request, db, user, group_id, True, rcon=scope == "rcon")
        if isinstance(access, RedirectResponse):
            return access
        if scope == "all" and not permissions:
            # A missing checkbox payload must not create an unrestricted
            # sub-admin.  Keep the safe, useful default for keyboard/manual
            # submissions as well as the normal browser form.
            permissions = ["reply"]
        if scope == "all":
            scope = "group"
        try:
            add_group_sub_admin(
                group_id,
                target,
                str(user.id),
                db,
                permissions=permissions,
                scope=scope,
            )
            _snapshot_and_log(request, db, user, group_id, "sub_admin_add", "添加分群管理员", {"user_id": target})
            _flash(request, "管理员权限已保存", "success")
        except PortalError as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(_group_path(user, group_id, "#rcon-permissions" if scope == "rcon" else "#sub-admins"))

    @app.post("/user/groups/{group_id}/sub-admins/{target_id}/delete")
    @app.post("/admin/groups/{group_id}/sub-admins/{target_id}/delete")
    async def remove_sub_admin(group_id: str, target_id: str, request: Request, db: Session = Depends(get_db)):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        await _validated_form(request)
        try:
            add_group_sub_admin(group_id, target_id, str(user.id), db, permissions=[], scope="group")
            _snapshot_and_log(request, db, user, group_id, "sub_admin_delete", "移除群管权限", {"user_id": target_id})
            _flash(request, "已移除群管权限", "success")
        except PortalError as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(_group_path(user, group_id, "#sub-admins"))

    @app.post("/user/groups/{group_id}/player-replies")
    @app.post("/admin/groups/{group_id}/player-replies")
    async def create_player_reply(group_id: str, request: Request, db: Session = Depends(get_db)):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        form = await _validated_form(request)
        target = str(form.get("user_id", "")).strip()
        messages = str(form.get("messages", "")).splitlines()
        try:
            add_user_reply(
                group_id,
                target,
                messages,
                "at_user" in form,
                db,
                user.id,
                enabled="enabled" in form,
            )
            _snapshot_and_log(request, db, user, group_id, "player_reply_add", "添加用户专属回复", {"user_id": target})
            _flash(request, "用户专属回复已保存", "success")
        except PortalError as exc:
            db.rollback()
            _flash(request, str(exc), "error")
        return _redirect(_group_path(user, group_id, "#player-replies"))

    @app.post("/user/groups/{group_id}/player-replies/{target_id}/delete")
    @app.post("/admin/groups/{group_id}/player-replies/{target_id}/delete")
    async def remove_player_reply(group_id: str, target_id: str, request: Request, db: Session = Depends(get_db)):
        user = _require_user(request, db)
        if isinstance(user, RedirectResponse):
            return user
        access = _owned_group_or_redirect(request, db, user, group_id, True)
        if isinstance(access, RedirectResponse):
            return access
        await _validated_form(request)
        delete_user_reply(group_id, target_id, db, user.id)
        _snapshot_and_log(request, db, user, group_id, "player_reply_delete", "删除用户专属回复", {"user_id": target_id})
        _flash(request, "用户专属回复已删除", "success")
        return _redirect(_group_path(user, group_id, "#player-replies"))

    return app
