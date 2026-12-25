"""Relational group configuration with a compatible snapshot for older sync clients."""

from __future__ import annotations

from copy import deepcopy
from hashlib import sha256
import json
import re

from sqlalchemy import delete, insert, select, update
from sqlalchemy.engine import Connection, Engine
from sqlalchemy.orm import Session, load_only
from sqlalchemy.orm.attributes import set_committed_value

from .models import (
    GroupConfig,
    GroupConfigSnapshot,
    GroupFeatureSetting,
    GroupFeatureSwitch,
    GroupSection,
)
from .sync_projection import retire_server_config


_SECTIONS = {
    "replies", "player_replies", "timed_messages", "timed_message_settings",
    "sub_admins", "lottery", "portal_actions", "blacklist_settings",
    "mute_settings", "kick_settings", "member_names", "member_titles",
}
_PARTS = (
    (GroupFeatureSetting.__table__, "feature_key", "settings_json"),
    (GroupFeatureSwitch.__table__, "feature_key", "enabled"),
    (GroupSection.__table__, "section_key", "value_json"),
)


def valid_config(config: object) -> bool:
    """A missing feature map is valid on old rows. A malformed one cannot be split safely."""
    return isinstance(config, dict) and isinstance(config.get("features", {}), dict)


def _digest(config: dict) -> str:
    raw = json.dumps(config, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
    return sha256(raw.encode("utf-8")).hexdigest()


def _split(config: dict):
    base = dict(config)
    sections = {key: base.pop(key) for key in sorted(_SECTIONS.intersection(base))}
    settings = {}
    switches = {}
    features = base.get("features")
    if isinstance(features, dict):
        base["features"] = dict(features)
        for key, value in features.items():
            # Preserve legacy scalars, unknown key formats, and non-boolean
            # enabled values exactly, including an absent enabled field.
            if not isinstance(value, dict) or not re.fullmatch("[a-z0-9_]{1,64}", key):
                continue
            params = dict(base["features"].pop(key))
            if isinstance(params.get("enabled"), bool):
                switches[key] = params.pop("enabled")
            settings[key] = params
    return base, (settings, switches, sections)


def write_config(
    connection: Connection, snapshot_id: int, config: dict, previous: dict | None = None
) -> None:
    """Apply only changed keys under the parent snapshot's write lock."""
    if not valid_config(config):
        raise ValueError("群配置格式异常，已取消写入。")
    table = GroupConfig.__table__
    base, parts = _split(config)
    old_hash = connection.scalar(
        select(table.c.snapshot_hash).where(table.c.snapshot_id == snapshot_id).with_for_update()
    )
    values = {"base_json": base, "snapshot_hash": _digest(config)}
    if old_hash is None:
        connection.execute(insert(table).values(snapshot_id=snapshot_id, **values))
        old_parts = ({}, {}, {})
    else:
        connection.execute(update(table).where(table.c.snapshot_id == snapshot_id).values(**values))
        # A previous portal release can write the compatibility snapshot during
        # a rolling upgrade. Replace stale parts without assuming their shape.
        if isinstance(previous, dict) and _digest(previous) == old_hash:
            _, old_parts = _split(previous)
        else:
            for child, _, _ in _PARTS:
                connection.execute(delete(child).where(child.c.snapshot_id == snapshot_id))
            old_parts = ({}, {}, {})

    for (child, key_field, value_field), old, new in zip(_PARTS, old_parts, parts):
        changed = {
            key for key in old.keys() | new.keys()
            if key not in old or key not in new or old[key] != new[key]
        }
        removed = changed.intersection(old)
        if removed:
            connection.execute(delete(child).where(
                child.c.snapshot_id == snapshot_id, child.c[key_field].in_(removed)
            ))
        rows = [
            {"snapshot_id": snapshot_id, key_field: key, value_field: new[key]}
            for key in sorted(changed.intersection(new))
        ]
        if rows:
            connection.execute(insert(child), rows)


def _read_configs(db: Session, pending: dict[int, GroupConfigSnapshot], locked: bool) -> dict:
    """Return only complete projections from the same version as the snapshot."""
    if not pending:
        return {}

    def query(statement):
        return db.execute(statement.with_for_update() if locked else statement)

    bases = query(select(
        GroupConfig.snapshot_id, GroupConfig.base_json, GroupConfig.snapshot_hash
    ).where(GroupConfig.snapshot_id.in_(pending)))
    configs = {}
    hashes = {}
    for sid, base, digest in bases:
        if isinstance(base, dict) and digest == _digest(pending[sid].config_json):
            configs[sid] = base
            hashes[sid] = digest
    if not configs:
        return {}
    for table, key, value in _PARTS:
        rows = query(select(
            table.c.snapshot_id, table.c[key], table.c[value]
        ).where(table.c.snapshot_id.in_(configs)))
        for sid, name, data in rows:
            config = configs.get(sid)
            if config is None:
                continue
            features = config.get("features")
            if table is GroupSection.__table__:
                config[name] = data
            elif not isinstance(features, dict):
                del configs[sid]
            elif table is GroupFeatureSetting.__table__:
                features[name] = data
            elif isinstance(features.get(name), dict):
                features[name]["enabled"] = data
            else:
                del configs[sid]
    return {sid: data for sid, data in configs.items() if _digest(data) == hashes[sid]}


def load_configs(db: Session, snapshots: list[GroupConfigSnapshot], *, locked: bool = False) -> None:
    """Use the compatibility copy on partial reads. Repair under the next write lock."""
    pending = {
        row.id: row for row in snapshots
        if row.id is not None and valid_config(row.config_json) and row not in db.dirty
    }
    configs = _read_configs(db, pending, locked)
    for sid, row in pending.items():
        if sid in configs:
            set_committed_value(row, "config_json", configs[sid])
        elif locked:
            write_config(db.connection(), sid, row.config_json)


def migrate_snapshots(engine: Engine) -> int:
    """Backfill in bounded transactions and resume on the next launch after interruption."""
    last_id = 0
    migrated = 0
    while True:
        with Session(engine) as db, db.begin():
            rows = db.scalars(
                select(GroupConfigSnapshot)
                .options(load_only(GroupConfigSnapshot.id, GroupConfigSnapshot.config_json))
                .where(GroupConfigSnapshot.id > last_id)
                .order_by(GroupConfigSnapshot.id)
                .limit(100)
                .with_for_update()
            ).all()
            if not rows:
                return migrated
            # Never rebuild good child rows from a malformed compatibility copy.
            pending = {row.id: row for row in rows if valid_config(row.config_json)}
            existing = _read_configs(db, pending, locked=True)
            for sid, row in pending.items():
                # Run the pre-existing retired-field migration in the same
                # bounded, locked batch so it cannot revert a concurrent edit.
                cleaned = deepcopy(row.config_json)
                retire_server_config(cleaned)
                if sid not in existing:
                    write_config(db.connection(), sid, row.config_json)
                    migrated += 1
                if row.config_json != cleaned:
                    row.config_json = cleaned
            last_id = rows[-1].id
