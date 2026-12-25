"""Paid RCON prize-pool draws with idempotent 熊币 charges."""

from __future__ import annotations

import asyncio
import secrets
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from uuid import uuid4
from weakref import WeakValueDictionary

from .gift_inventory import card_id
from .rcon import RconError, RconReceipt, _WriteRejected
from .signin import _ledger, fingerprint

ZONE = timezone(timedelta(hours=8))
MAX_BALANCE = 9_007_199_254_740_991
# One worker can receive the same QQ event from several bot accounts.
# Serialize payment and settlement for each pool, without holding SQLite over I/O.
_pool_locks = WeakValueDictionary()


def _schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS rcon_draw_orders (
        order_id TEXT PRIMARY KEY,
        scope_id TEXT NOT NULL,
        member TEXT NOT NULL,
        steam TEXT NOT NULL,
        pool_id TEXT NOT NULL,
        pool_name TEXT NOT NULL,
        address TEXT NOT NULL,
        fee INTEGER NOT NULL,
        day TEXT NOT NULL,
        state TEXT NOT NULL,
        expected_balance TEXT,
        prize_id TEXT,
        prize_name TEXT,
        prize_kind TEXT,
        description TEXT NOT NULL DEFAULT '',
        code_hash TEXT,
        code TEXT,
        delivered INTEGER NOT NULL DEFAULT 0,
        delivery_token TEXT,
        delivery_expire INTEGER NOT NULL DEFAULT 0,
        created_at INTEGER NOT NULL
    )""")
    db.execute("CREATE INDEX IF NOT EXISTS rcon_draw_member_day ON rcon_draw_orders(scope_id,member,day,state)")
    db.execute("""CREATE INDEX IF NOT EXISTS rcon_draw_prize_wins
                  ON rcon_draw_orders(scope_id,pool_id,prize_id) WHERE state='won'""")
    db.execute("""CREATE TABLE IF NOT EXISTS rcon_draw_retries (
        message_order TEXT PRIMARY KEY, original_order TEXT NOT NULL)""")
    columns = {row[1] for row in db.execute("PRAGMA table_info(rcon_draw_orders)")}
    if "delivery_token" not in columns:
        db.execute("ALTER TABLE rcon_draw_orders ADD COLUMN delivery_token TEXT")
    if "delivery_expire" not in columns:
        db.execute("ALTER TABLE rcon_draw_orders ADD COLUMN delivery_expire INTEGER NOT NULL DEFAULT 0")


def _database(folder):
    folder = folder or Path.home() / ".joker-cards"
    folder.mkdir(parents=True, exist_ok=True)
    return folder


def _create_order(folder, order_id, group, member, steam, pool, address, *, check_prizes=False):
    with _ledger(_database(folder)) as db:
        db.row_factory = sqlite3.Row
        _schema(db)
        current = db.execute(
            """SELECT * FROM rcon_draw_orders WHERE order_id=COALESCE(
                (SELECT original_order FROM rcon_draw_retries WHERE message_order=?), ?
            )""", (order_id, order_id),
        ).fetchone()
        if current:
            if current["scope_id"] != group or current["member"] != member or current["pool_id"] != pool["id"]:
                raise RconError("本条消息已经关联另一笔抽奖，请重新发送新的指令。")
            if current["state"] in {"ready", "debit", "paid"} and current["steam"] != steam:
                raise RconError(f"抽奖绑定已变更，请联系管理员查询流水 {current['order_id']}。")
            if check_prizes and current["state"] == "ready":
                _check_prizes(db, group, pool)
            return dict(current)
        if check_prizes:
            pending = db.execute(
                """SELECT * FROM rcon_draw_orders WHERE scope_id=? AND member=? AND pool_id=?
                   AND state IN ('ready','debit','paid','review') ORDER BY created_at LIMIT 1""",
                (group, member, pool["id"]),
            ).fetchone()
            if pending:
                if pending["steam"] != steam or pending["address"] != address or pending["state"] == "review":
                    raise RconError(f"上次抽奖待核对，请联系管理员查询流水 {pending['order_id']}。")
                if pending["state"] == "ready":
                    _check_prizes(db, group, pool)
                db.execute("INSERT INTO rcon_draw_retries VALUES(?,?)", (order_id, pending["order_id"]))
                return dict(pending)
            _check_prizes(db, group, pool)
        day = datetime.now(ZONE).date().isoformat()
        limit = int(pool.get("daily_limit", 0) or 0)
        if limit:
            count = db.execute(
                "SELECT COUNT(*) FROM rcon_draw_orders WHERE scope_id=? AND member=? AND pool_id=? AND day=? AND state!='declined'",
                (group, member, pool["id"], day),
            ).fetchone()[0]
            if count >= limit:
                raise RconError(f"本奖池每人每天最多抽取 {limit} 次。")
        db.execute(
            "INSERT INTO rcon_draw_orders(order_id,scope_id,member,steam,pool_id,pool_name,address,fee,day,state,created_at) VALUES(?,?,?,?,?,?,?,?,?,'ready',?)",
            (order_id, group, member, steam, pool["id"], pool["name"], address, pool["fee"], day, int(time.time())),
        )
        return dict(db.execute("SELECT * FROM rcon_draw_orders WHERE order_id=?", (order_id,)).fetchone())


def _order(folder, order_id):
    with _ledger(_database(folder)) as db:
        db.row_factory = sqlite3.Row
        _schema(db)
        row = db.execute("SELECT * FROM rcon_draw_orders WHERE order_id=?", (order_id,)).fetchone()
        return dict(row) if row else None


def _save_order(folder, order_id, state, *, expected=None):
    with _ledger(_database(folder)) as db:
        _schema(db)
        db.execute(
            """UPDATE rcon_draw_orders SET state=?, expected_balance=COALESCE(?,expected_balance)
               WHERE order_id=? AND state IN ('ready','debit','paid')""",
            (state, expected, order_id),
        )


async def _charge(channel, folder, order, pool):
    order_id, steam = order["order_id"], order["steam"]
    if channel.address != order["address"]:
        await asyncio.to_thread(_save_order, folder, order_id, "review")
        return RconReceipt(order_id, "review", "抽奖期间 RCON 连接发生变化，请管理员核对原扣款流水。")
    new_charge = order["state"] == "ready"
    if new_charge:
        try:
            player = await channel.player(steam, writable="amount")
            balance = str(player.get("amount", ""))
            if not balance.isdecimal() or len(balance) > 16 or int(balance) > MAX_BALANCE:
                raise RconError("熊币余额无效，请联系管理员核对服务器数据。")
            if int(balance) < order["fee"]:
                raise RconError(f"熊币余额不足，本次抽奖需要 {order['fee']} 熊币，当前余额为 {balance}。")
        except RconError:
            await asyncio.to_thread(_save_order, folder, order_id, "declined")
            raise
        await asyncio.to_thread(_save_order, folder, order_id, "debit", expected=balance)
        order = {**order, "state": "debit", "expected_balance": balance}

    if order["state"] == "paid":
        return None
    if order["state"] in {"declined", "review"}:
        return RconReceipt(order_id, "failed" if order["state"] == "declined" else "review", "原抽奖扣款已经结束，请勿重复发送。")
    if order["state"] != "debit":
        return RconReceipt(order_id, "unknown", "抽奖扣款状态待核对，请联系管理员查看原流水。")

    result = None
    try:
        try:
            result = await channel.request("/requests", params={"requestId": order_id})
        except RconError as exc:
            if str(exc) != "request_not_found":
                raise
        if result is None:
            if not new_charge:
                await asyncio.to_thread(_check_retry_prizes, folder, order, pool)
            before = int(order["expected_balance"])
            result = await channel.request(
                "/player/update",
                body={
                    "requestId": order_id,
                    "steamId": steam,
                    "expected": {"amount": str(before)},
                    "fields": {"amount": before - order["fee"]},
                },
            )
        receipt = await channel.receipt(
            order_id,
            steam,
            result,
            action="抽奖扣费",
            expected_fields={"amount": int(order["expected_balance"]) - order["fee"]},
        )
    except _WriteRejected as exc:
        if str(exc) != "request_id_conflict":
            await asyncio.to_thread(_save_order, folder, order_id, "declined")
            return RconReceipt(order_id, "failed", f"抽奖扣款失败，{exc.user_message()}本次未开奖。")
        await asyncio.to_thread(_save_order, folder, order_id, "review")
        return RconReceipt(order_id, "review", "抽奖扣款流水冲突，请管理员核对原流水。")
    except RconError as exc:
        return RconReceipt(
            order_id, "unknown",
            f"抽奖扣款待确认，请稍后再次发送本奖池指令查询原流水 {order_id}。",
            str(exc),
        )
    if receipt.state == "succeeded":
        await asyncio.to_thread(_save_order, folder, order_id, "paid")
        return None
    if receipt.state == "failed":
        await asyncio.to_thread(_save_order, folder, order_id, "declined")
    elif receipt.state == "review":
        await asyncio.to_thread(_save_order, folder, order_id, "review")
    if receipt.state in {"queued", "running"}:
        return RconReceipt(order_id, receipt.state, "抽奖扣款处理中，请稍后再次发送本奖池指令查询结果。")
    return RconReceipt(order_id, receipt.state, receipt.message)


def _check_prizes(db, group, pool):
    if type(pool.get("fee")) is not int or not 1 <= pool["fee"] <= 1_000_000_000:
        raise RconError("奖池费用配置无效，本次未扣费。")
    total = 0
    for prize in pool.get("awards", []):
        if not isinstance(prize, dict) or not prize.get("id") or not prize.get("name"):
            raise RconError("奖品信息不完整，本次未扣费。")
        probability = prize.get("probability_bp")
        if type(probability) is not int or probability < 0 or prize.get("kind") not in {"code", "manual"}:
            raise RconError("奖品配置无效，本次未扣费。")
        total += probability
    if total > 10_000:
        raise RconError("奖品概率合计超过 100%，本次未扣费。")
    if not total or not _available_prizes(db, {"scope_id": group}, pool):
        raise RconError("本奖池暂无可抽取的奖品，本次未扣费，也不占用抽奖次数。")


def _check_retry_prizes(folder, order, pool):
    # A retry may arrive long after a timeout. Never submit a new write
    # against a depleted pool while resolving an earlier request.
    with _ledger(_database(folder)) as db:
        _schema(db)
        _check_prizes(db, order["scope_id"], pool)


def _unclaimed_codes(db, codes):
    # Batch lookups stay within SQLite's parameter limit even for a full import.
    available = []
    for offset in range(0, len(codes), 500):
        batch = {card_id(code): code for code in codes[offset:offset + 500] if code}
        if not batch:
            continue
        placeholders = ",".join("?" for _ in batch)
        used = {row[0] for row in db.execute(
            f"SELECT card FROM claims WHERE card IN ({placeholders})", tuple(batch)
        )}
        available.extend((code, key) for key, code in batch.items() if key not in used)
    return available


def _available_prizes(db, order, pool):
    wins = dict(db.execute(
        """SELECT prize_id, COUNT(*) FROM rcon_draw_orders
           WHERE scope_id=? AND pool_id=? AND state='won' GROUP BY prize_id""",
        (order["scope_id"], pool["id"]),
    ))
    eligible = []
    for prize in pool.get("awards", []):
        probability = prize.get("probability_bp", 0)
        if type(probability) is not int or probability <= 0:
            continue
        limit = int(prize.get("win_limit", 0) or 0)
        if limit and wins.get(prize["id"], 0) >= limit:
            continue
        available = []
        if prize.get("kind") == "code":
            available = _unclaimed_codes(db, prize.get("codes", []))
            if not available:
                continue
        eligible.append((prize, probability, available))
    return eligible


def _record_outcome(folder, order_id, pool):
    with _ledger(_database(folder)) as db:
        db.row_factory = sqlite3.Row
        _schema(db)
        order = db.execute("SELECT * FROM rcon_draw_orders WHERE order_id=?", (order_id,)).fetchone()
        if not order:
            raise RconError("抽奖记录暂不可用，请联系管理员核对。")
        order = dict(order)
        if order["state"] in {"won", "empty"}:
            return order
        if order["state"] != "paid":
            raise RconError("抽奖扣款尚未确认，本次未开奖。")
        eligible = _available_prizes(db, order, pool)
        total = sum(weight for _, weight, _ in eligible)
        if not total or total > 10_000:
            # Keep the paid order resumable if stock changed while the receipt was pending.
            raise RconError(f"扣款已确认，奖池待管理员补货或修正。请稍后重新发送原指令继续开奖，流水 {order_id}。")
        selected = None
        ticket = secrets.randbelow(10_000)
        cursor = 0
        for prize, weight, available in eligible:
            cursor += weight
            if ticket < cursor:
                selected = (prize, available)
                break
        if selected is None:
            db.execute("UPDATE rcon_draw_orders SET state='empty' WHERE order_id=?", (order_id,))
            return dict(db.execute("SELECT * FROM rcon_draw_orders WHERE order_id=?", (order_id,)).fetchone())
        prize, available = selected
        code, code_hash = (secrets.choice(available) if available else (None, None))
        if code_hash:
            db.execute(
                "INSERT INTO claims(id,steam,field,reward,card) VALUES(?,?,?,?,?)",
                (order_id, order["steam"], "rcon_draw_code", 0, code_hash),
            )
        db.execute(
            "UPDATE rcon_draw_orders SET state='won',prize_id=?,prize_name=?,prize_kind=?,description=?,code_hash=?,code=? WHERE order_id=?",
            (prize["id"], prize["name"], prize["kind"], prize.get("description", ""), code_hash, code, order_id),
        )
        return dict(db.execute("SELECT * FROM rcon_draw_orders WHERE order_id=?", (order_id,)).fetchone())


def _delivery_lease(folder, order_id):
    with _ledger(_database(folder)) as db:
        db.row_factory = sqlite3.Row
        _schema(db)
        now = int(time.time())
        token = uuid4().hex
        updated = db.execute(
            "UPDATE rcon_draw_orders SET delivery_token=?,delivery_expire=? WHERE order_id=? AND state='won' AND prize_kind='code' AND delivered=0 AND (delivery_expire<=? OR delivery_token IS NULL)",
            (token, now + 180, order_id, now),
        ).rowcount
        if not updated:
            return None
        return dict(db.execute("SELECT * FROM rcon_draw_orders WHERE order_id=?", (order_id,)).fetchone())


def _finish_delivery(folder, order_id, token, sent):
    with _ledger(_database(folder)) as db:
        _schema(db)
        if sent:
            db.execute(
                "UPDATE rcon_draw_orders SET delivered=1,code=NULL,delivery_token=NULL,delivery_expire=0 WHERE order_id=? AND delivery_token=?",
                (order_id, token),
            )
        else:
            db.execute(
                "UPDATE rcon_draw_orders SET delivery_token=NULL,delivery_expire=0 WHERE order_id=? AND delivery_token=?",
                (order_id, token),
            )


async def _send_code(folder, order, send_private):
    leased = await asyncio.to_thread(_delivery_lease, folder, order["order_id"])
    if not leased:
        return False
    text = f"抽奖奖品：{leased['prize_name']}\n卡密：{leased['code']}"
    if leased.get("description"):
        text += "\n介绍：" + leased["description"]
    try:
        sent = bool(await send_private(text))
    except Exception:
        sent = False
    await asyncio.to_thread(_finish_delivery, folder, leased["order_id"], leased["delivery_token"], sent)
    return sent


def resolve_draw_pool(settings, text):
    parts = str(text or "").strip().split(maxsplit=1)
    if not parts:
        return ""
    token = parts[0].lstrip("/／").casefold()
    pools = settings.get("draw_modules", []) if isinstance(settings, dict) else []
    if isinstance(pools, dict):
        pools = list(pools.values())
    for pool in pools if isinstance(pools, list) else []:
        if not isinstance(pool, dict):
            continue
        aliases = [part.strip().lstrip("/／").casefold() for part in str(pool.get("command", "")).split("|")]
        if token in aliases:
            return str(pool.get("id", ""))
    return ""


def list_pools(settings, group=None, *, folder=None):
    pools = settings.get("draw_modules", []) if isinstance(settings, dict) else []
    if isinstance(pools, dict):
        pools = list(pools.values())
    active = [pool for pool in pools if isinstance(pool, dict) and pool.get("enabled")]
    if not active:
        return "本群暂无启用的抽奖奖池。"
    lines = ["抽奖奖池"]
    if group is None:
        for pool in active:
            total = sum(prize.get("probability_bp", 0) for prize in pool.get("awards", []))
            lines.append(_pool_summary(pool, total))
    else:
        with _ledger(_database(folder)) as db:
            _schema(db)
            for pool in active:
                eligible = _available_prizes(db, {"scope_id": str(group)}, pool)
                lines.append(_pool_summary(pool, sum(weight for _, weight, _ in eligible)))
    return "\n".join(lines)


def _pool_summary(pool, total):
    name = pool.get("name", "抽奖")
    if not total:
        return f"{name} · 暂无可抽奖品，已暂停"
    command = pool["command"].split("|")[0]
    limit = pool.get("daily_limit")
    quota = f"每日限 {limit} 次" if limit else "每日不限次数"
    return f"{name} · {pool['fee']} 熊币/次 · {quota} · 空奖 {(10_000 - total) / 100:g}% · 指令：{command}"


async def draw(channel, group, member, steam, pool, source, send_private, *, folder=None):
    if not source or str(source) == "0":
        raise RconError("无法识别本条消息，请重新发送抽奖指令。")
    if not isinstance(pool, dict) or not pool.get("enabled"):
        raise RconError("这个抽奖奖池当前未启用。")
    order_id = "joker-" + fingerprint(f"rcon-draw:{group}:{member}:{pool['id']}:{source}")[:32]
    lock_key = (asyncio.get_running_loop(), str(folder), str(group), pool["id"])
    lock = _pool_locks.setdefault(lock_key, asyncio.Lock())
    async with lock:
        order = await asyncio.to_thread(
            _create_order, folder, order_id, str(group), str(member), str(steam), pool,
            channel.address, check_prizes=True,
        )
        if order["state"] not in {"won", "empty"}:
            charge = await _charge(channel, folder, order, pool)
            if charge is not None:
                return charge
            order = await asyncio.to_thread(_record_outcome, folder, order["order_id"], pool)
    if order["state"] == "empty":
        return f"本次是空奖，已扣除 {order['fee']} 熊币。"
    if order["prize_kind"] == "code":
        sent = order["delivered"] or await _send_code(folder, order, send_private)
        if sent:
            return f"恭喜抽中「{order['prize_name']}」，卡密已私聊发送。已扣除 {order['fee']} 熊币。"
        return f"恭喜抽中「{order['prize_name']}」，请开启机器人私聊后在群内发送「领取抽奖奖品」。已扣除 {order['fee']} 熊币。"
    description = (" " + order["description"]) if order.get("description") else ""
    return f"恭喜抽中「{order['prize_name']}」！{description} 已扣除 {order['fee']} 熊币。"


def _next_claim(folder, group, member):
    with _ledger(_database(folder)) as db:
        db.row_factory = sqlite3.Row
        _schema(db)
        row = db.execute(
            "SELECT order_id FROM rcon_draw_orders WHERE scope_id=? AND member=? AND state='won' AND prize_kind='code' AND delivered=0 ORDER BY created_at LIMIT 1",
            (str(group), str(member)),
        ).fetchone()
        return row["order_id"] if row else ""


async def claim_prize(group, member, send_private, *, folder=None):
    order_id = await asyncio.to_thread(_next_claim, folder, group, member)
    if not order_id:
        return "本群没有待领取的抽奖卡密。"
    order = await asyncio.to_thread(_order, folder, order_id)
    sent = await _send_code(folder, order, send_private)
    if sent:
        return f"「{order['prize_name']}」卡密已私聊发送。"
    return "私聊发送未成功，请开启机器人私聊后重试「领取抽奖奖品」。"
