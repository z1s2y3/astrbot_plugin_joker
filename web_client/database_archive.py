"""Retain and list complete game SQLite versions in the portal database."""

from __future__ import annotations

import hashlib
import json
import zlib
from datetime import timezone
from zoneinfo import ZoneInfo
from sqlalchemy import select
from sqlalchemy.orm import Session
from sqlalchemy.exc import IntegrityError

from .models import (
    PortalDatabaseArchive,
    PortalDatabaseArchiveChunk,
    PortalDatabaseSnapshot,
)

CHUNK_BYTES = 256 * 1024
MAX_DATABASE_BYTES = 256 * 1024 * 1024
CHUNK_MANIFEST_PREFIX = b"JOKER-DB-CHUNKS-1\n"


def _store_chunks(db: Session, owner_id: int, data: bytes) -> bytes:
    hashes = []
    blocks = {}
    for offset in range(0, len(data), CHUNK_BYTES):
        block = data[offset : offset + CHUNK_BYTES]
        digest = hashlib.sha256(block).hexdigest()
        hashes.append(digest)
        blocks[digest] = block
    present = set(
        db.scalars(
            select(PortalDatabaseArchiveChunk.sha256).where(
                PortalDatabaseArchiveChunk.owner_user_id == owner_id,
                PortalDatabaseArchiveChunk.sha256.in_(blocks),
            )
        )
    )
    for digest in sorted(blocks.keys() - present):
        block = blocks[digest]
        try:
            with db.begin_nested():
                db.add(
                    PortalDatabaseArchiveChunk(
                        owner_user_id=owner_id,
                        sha256=digest,
                        size_bytes=len(block),
                        compressed_data=zlib.compress(block, level=1),
                    )
                )
                db.flush()
        except IntegrityError:
            if db.get(PortalDatabaseArchiveChunk, (owner_id, digest)) is None:
                raise
    return CHUNK_MANIFEST_PREFIX + json.dumps(hashes, separators=(",", ":")).encode(
        "ascii"
    )


def read_database_archive(db: Session, archive: PortalDatabaseArchive) -> bytes:
    stored = bytes(archive.database_data)
    if stored.startswith(CHUNK_MANIFEST_PREFIX):
        try:
            if len(stored) > 100_000:
                raise ValueError("archive manifest too large")
            hashes = json.loads(stored[len(CHUNK_MANIFEST_PREFIX) :])
            if (
                not isinstance(hashes, list)
                or not 1 <= len(hashes) <= MAX_DATABASE_BYTES // CHUNK_BYTES
            ):
                raise ValueError("invalid archive manifest")
            if any(
                not isinstance(value, str)
                or len(value) != 64
                or any(c not in "0123456789abcdef" for c in value)
                for value in hashes
            ):
                raise ValueError("invalid archive block hash")
            rows = db.scalars(
                select(PortalDatabaseArchiveChunk).where(
                    PortalDatabaseArchiveChunk.owner_user_id == archive.owner_user_id,
                    PortalDatabaseArchiveChunk.sha256.in_(set(hashes)),
                )
            )
            chunks = {}
            for row in rows:
                inflater = zlib.decompressobj()
                block = inflater.decompress(bytes(row.compressed_data), CHUNK_BYTES + 1)
                if (
                    not inflater.eof
                    or len(block) != row.size_bytes
                    or len(block) > CHUNK_BYTES
                    or hashlib.sha256(block).hexdigest() != row.sha256
                ):
                    raise ValueError("archive block checksum mismatch")
                chunks[row.sha256] = block
            body = bytearray()
            for digest in hashes:
                body.extend(chunks[digest])
                if len(body) > MAX_DATABASE_BYTES:
                    raise ValueError("archive file too large")
            stored = bytes(body)
        except (ValueError, KeyError, TypeError, zlib.error) as exc:
            raise ValueError("数据库存档不完整或校验失败") from exc
    if (
        len(stored) != archive.size_bytes
        or hashlib.sha256(stored).hexdigest() != archive.sha256
    ):
        raise ValueError("数据库存档校验失败")
    return stored


def archive_database(
    db: Session,
    owner_id: int,
    group_id: str,
    profile_id: str,
    revision: int,
    data: bytes,
    digest: str | None = None,
) -> None:
    actual_digest = hashlib.sha256(data).hexdigest()
    if len(data) > MAX_DATABASE_BYTES or (
        digest is not None and digest != actual_digest
    ):
        raise ValueError("数据库存档校验失败")
    digest = actual_digest
    present = db.scalar(
        select(PortalDatabaseArchive.id).where(
            PortalDatabaseArchive.owner_user_id == owner_id,
            PortalDatabaseArchive.group_id == group_id,
            PortalDatabaseArchive.profile_id == profile_id,
            PortalDatabaseArchive.sha256 == digest,
        )
    )
    if present is not None:
        return
    manifest = _store_chunks(db, owner_id, data)
    try:
        with db.begin_nested():
            db.add(
                PortalDatabaseArchive(
                    owner_user_id=owner_id,
                    group_id=group_id,
                    profile_id=profile_id,
                    revision=revision,
                    sha256=digest,
                    size_bytes=len(data),
                    database_data=manifest,
                )
            )
            db.flush()
    except IntegrityError:
        if (
            db.scalar(
                select(PortalDatabaseArchive.id).where(
                    PortalDatabaseArchive.owner_user_id == owner_id,
                    PortalDatabaseArchive.group_id == group_id,
                    PortalDatabaseArchive.profile_id == profile_id,
                    PortalDatabaseArchive.sha256 == digest,
                )
            )
            is None
        ):
            raise


def ensure_existing_archived(db: Session, owner_id: int, group_id: str) -> None:
    """Backfill old live snapshots once, without loading already archived BLOBs."""
    rows = db.execute(
        select(
            PortalDatabaseSnapshot.id,
            PortalDatabaseSnapshot.profile_id,
            PortalDatabaseSnapshot.sha256,
        ).where(
            PortalDatabaseSnapshot.owner_user_id == owner_id,
            PortalDatabaseSnapshot.group_id == group_id,
        )
    ).all()
    for snapshot_id, profile_id, digest in rows:
        exists = db.scalar(
            select(PortalDatabaseArchive.id).where(
                PortalDatabaseArchive.owner_user_id == owner_id,
                PortalDatabaseArchive.group_id == group_id,
                PortalDatabaseArchive.profile_id == profile_id,
                PortalDatabaseArchive.sha256 == digest,
            )
        )
        if exists is None:
            row = db.get(PortalDatabaseSnapshot, snapshot_id)
            if row is not None:
                archive_database(
                    db,
                    owner_id,
                    group_id,
                    profile_id,
                    row.revision,
                    bytes(row.database_data),
                    row.sha256,
                )


def list_database_archives(
    db: Session, owner_id: int, group_id: str, *, limit: int = 20, offset: int = 0
) -> list[dict]:
    fields = (
        PortalDatabaseArchive.id,
        PortalDatabaseArchive.profile_id,
        PortalDatabaseArchive.revision,
        PortalDatabaseArchive.sha256,
        PortalDatabaseArchive.size_bytes,
        PortalDatabaseArchive.created_at,
    )
    rows = [
        dict(row)
        for row in db.execute(
            select(*fields)
            .where(
                PortalDatabaseArchive.owner_user_id == owner_id,
                PortalDatabaseArchive.group_id == group_id,
            )
            .order_by(PortalDatabaseArchive.id.desc())
            .offset(max(0, offset))
            .limit(max(1, min(100, limit)))
        ).mappings()
    ]
    for row in rows:
        row["created_text"] = (
            row["created_at"]
            .replace(tzinfo=timezone.utc)
            .astimezone(ZoneInfo("Asia/Shanghai"))
            .strftime("%Y-%m-%d %H:%M")
        )
    return rows
