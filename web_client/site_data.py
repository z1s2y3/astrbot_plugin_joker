"""One portal database, one identity per login, and one owner per registered group."""

from __future__ import annotations

from copy import deepcopy
import json
from pathlib import Path
import re

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from .feature_schema import FEATURE_BY_KEY
from .global_config import get_global_feature_values
from .group_storage import valid_config
from .models import (
    GroupAccess,
    GroupConfig,
    GroupConfigSnapshot,
    GroupFeatureSetting,
    PortalFeedback,
    PortalReplyAsset,
    PortalSetting,
    PortalThemeAsset,
)
from .sync_projection import project_group_config

DEFAULTS_KEY = "portal_group_defaults"


def _public_defaults(source: dict) -> dict:
    """Only migrate public fields used by the portal, never machine credentials."""
    features = {}
    for key, spec in FEATURE_BY_KEY.items():
        values = get_global_feature_values(key, source)
        fields = {
            field.key: values[field.key]
            for field in spec.fields
            if not field.group_only and field.kind != "secret"
        }
        if fields:
            features[key] = fields
    projected = project_group_config({"features": features})
    permissions = {}
    modules = source.get("qqadmin", {})
    for key in features:
        module = modules.get(key) if isinstance(modules, dict) else None
        permission = module.get("use_permission") if isinstance(module, dict) else None
        if permission in ("member", "admin", "owner"):
            permissions[key] = {"use_permission": permission}
    return {"features": projected["features"], "qqadmin": permissions}


def portal_defaults(db: Session) -> dict:
    setting = db.get(PortalSetting, DEFAULTS_KEY)
    if setting is None:
        return _public_defaults({})
    return deepcopy(setting.value_json)


def needs_group_defaults(config: dict) -> bool:
    """An authorization-only record has no saved settings yet."""
    return not config.get("features") and config.keys() <= {"group_id", "features"}


def _read_object(path: Path) -> dict:
    value = json.loads(path.read_text(encoding="utf-8-sig"))
    if not isinstance(value, dict):
        raise ValueError(f"网站配置格式无效 {path.name}")
    return value


def _ensure_defaults(db: Session, data_root: Path | None) -> None:
    if db.get(PortalSetting, DEFAULTS_KEY) is not None:
        return
    source = {}
    if data_root is not None:
        path = data_root / "config" / "astrbot_plugin_joker_config.json"
        if path.is_file() and not path.is_symlink():
            source = _read_object(path)
    defaults = _public_defaults(source)
    try:
        with db.begin_nested():
            db.add(PortalSetting(key=DEFAULTS_KEY, value_json=defaults))
            db.flush()
    except IntegrityError:
        # Another startup worker already initialized this database.
        if db.get(PortalSetting, DEFAULTS_KEY, populate_existing=True, with_for_update=True) is None:
            raise


def initialize_site_data(db: Session, data_root: Path | None) -> int:
    """An existing defaults row says nothing about individual group imports."""
    _ensure_defaults(db, data_root)
    if data_root is None:
        return 0

    from .remote_store import save_web_config

    folder = data_root / "plugin_data" / "qqadmin" / "group_configs"
    if not folder.is_dir():
        return 0
    imported = 0
    for path in sorted(folder.glob("*.json")):
        group_id = path.stem
        if not re.fullmatch(r"[0-9]{5,20}", group_id) or path.is_symlink() or not path.is_file():
            continue
        snapshot = db.scalar(
            select(GroupConfigSnapshot)
            .where(GroupConfigSnapshot.group_id == group_id)
            .with_for_update()
        )
        if snapshot is not None and (
            snapshot.revision <= 0
            or snapshot.updated_by is not None
            or not valid_config(snapshot.config_json)
            or not needs_group_defaults(snapshot.config_json)
        ):
            continue
        access = db.scalar(
            select(GroupAccess.id).where(GroupAccess.group_id == group_id).with_for_update()
        )
        if access is None:
            continue
        config = _read_object(path)
        if not valid_config(config):
            raise ValueError(f"旧群配置的功能列表格式异常 {path.name}")
        if str(config.get("group_id", group_id)) != group_id:
            raise ValueError(f"群号与文件名不符 {path.name}")
        save_web_config(db, group_id, config, updated_by=None)
        imported += 1
    return imported


def account_data_counts(db: Session, user_ids: list[int]) -> dict[int, dict[str, int]]:
    """Count by login, resolving group data through the current ownership table."""
    result = {
        uid: {"groups": 0, "configs": 0, "features": 0, "replies": 0, "themes": 0, "feedback": 0}
        for uid in user_ids
    }
    if not result:
        return result
    groups = (
        select(
            GroupAccess.user_id,
            func.count(func.distinct(GroupAccess.id)),
            func.count(func.distinct(GroupConfig.snapshot_id)),
            func.count(GroupFeatureSetting.feature_key),
        )
        .outerjoin(GroupConfigSnapshot, GroupConfigSnapshot.group_id == GroupAccess.group_id)
        .outerjoin(GroupConfig, GroupConfig.snapshot_id == GroupConfigSnapshot.id)
        .outerjoin(GroupFeatureSetting, GroupFeatureSetting.snapshot_id == GroupConfig.snapshot_id)
        .where(GroupAccess.user_id.in_(user_ids))
        .group_by(GroupAccess.user_id)
    )
    for owner, total, configs, features in db.execute(groups):
        result[owner].update(groups=total, configs=configs, features=features)
    replies = (
        select(GroupAccess.user_id, func.count(PortalReplyAsset.id))
        .join(PortalReplyAsset, PortalReplyAsset.group_id == GroupAccess.group_id)
        .where(GroupAccess.user_id.in_(user_ids))
        .group_by(GroupAccess.user_id)
    )
    for owner, count in db.execute(replies):
        result[owner]["replies"] = count
    for key, owner_column in (
        ("themes", PortalThemeAsset.owner_user_id),
        ("feedback", PortalFeedback.user_id),
    ):
        totals = (
            select(owner_column, func.count())
            .where(owner_column.in_(user_ids))
            .group_by(owner_column)
        )
        for owner, count in db.execute(totals):
            result[owner][key] = count
    return result
