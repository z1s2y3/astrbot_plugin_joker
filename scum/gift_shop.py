"""Sell per-group card inventory using the economy server's conditional balance update."""
import asyncio
import re
import sqlite3
import time
from pathlib import Path
from uuid import uuid4

from .gift_inventory import card_id, card_versions, listed_cards, purchase_report, render_card_text, used_card_slots
from .rcon import RconError, _WriteRejected
from .signin import _ledger, fingerprint

MAX_BALANCE = 9_007_199_254_740_991


def catalog_message(products, *, group=None, folder=None):
    used = {}
    if group is not None:
        try:
            used = purchase_report(group, products, folder)["used"]
        except (OSError, sqlite3.Error):
            raise RconError("暂时无法核对礼品卡库存，请稍后重试。") from None
    lines = []
    for name, product in products.items():
        remaining = sum(card_id(code) not in used for code in listed_cards(product))
        if remaining:
            stock = f" · 剩余 {remaining} 张" if group is not None else ""
            lines.append(f"{name} · {product['price']} 熊币{stock}")
    return "\n".join(["礼品卡 · 发送「购买 商品名」下单", *lines]) if lines else "本群暂无在售礼品卡。"


def _order_schema(db):
    db.execute("""CREATE TABLE IF NOT EXISTS gift_purchases (
        id TEXT PRIMARY KEY, grp TEXT, buyer TEXT, name TEXT, price INTEGER, usage TEXT,
        server TEXT, steam TEXT, code TEXT, state TEXT, balance TEXT, lease TEXT, expires INTEGER,
        instructions TEXT NOT NULL DEFAULT '', unit TEXT, issued TEXT, generation TEXT, revoked INTEGER NOT NULL DEFAULT 0)""")
    columns = {column[1] for column in db.execute("PRAGMA table_info(gift_purchases)")}
    if "unit" not in columns:
        db.execute("ALTER TABLE gift_purchases ADD COLUMN unit TEXT")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS gift_purchased_unit ON gift_purchases(unit)
        WHERE unit IS NOT NULL AND state != 'failed'""")
    if "instructions" not in columns:
        db.execute("ALTER TABLE gift_purchases ADD COLUMN instructions TEXT NOT NULL DEFAULT ''")
    db.execute("""CREATE TABLE IF NOT EXISTS gift_messages (
        request TEXT PRIMARY KEY, purchase TEXT NOT NULL)""")
    if "issued" not in columns:
        db.execute("ALTER TABLE gift_purchases ADD COLUMN issued TEXT")
        db.execute("ALTER TABLE gift_purchases ADD COLUMN generation TEXT")
        db.execute("ALTER TABLE gift_purchases ADD COLUMN revoked INTEGER NOT NULL DEFAULT 0")
        db.execute("DROP INDEX IF EXISTS gift_open_order")
        db.execute("PRAGMA secure_delete=ON")
        # Older versions saved an extra copy until DM succeeded. Keep its identity only.
        for oid, code in db.execute("SELECT id,code FROM gift_purchases WHERE code IS NOT NULL").fetchall():
            db.execute("UPDATE gift_purchases SET issued=?,code=NULL WHERE id=?", (card_id(code), oid))
        db.execute("UPDATE gift_purchases SET instructions='' WHERE state IN ('sent','failed')")
    db.execute("""CREATE UNIQUE INDEX IF NOT EXISTS gift_open_order ON gift_purchases(grp,buyer,name)
        WHERE revoked=0 AND state NOT IN ('sent','failed')""")


def migrate_order_codes(folder=None, *, current_catalog=None):
    folder = folder or Path.home() / ".joker-cards"
    if (folder / "claims.sqlite").is_file():
        with _ledger(folder) as db:
            if not db.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='gift_purchases'").fetchone():
                return
            _order_schema(db)
            groups = [row[0] for row in db.execute("""SELECT DISTINCT grp FROM gift_purchases
                      WHERE revoked=0 AND state NOT IN ('sent','failed')""")]
        if current_catalog:
            for group in groups:
                reconcile_gift_orders(group, lambda: current_catalog(group), folder)


def _generation(product, original):
    batch = product.get("card_details", {}).get(original, {}).get("batch", 0)
    return f"{product.get('instance_id', '')}:{batch}:{card_id(original)}"


def _delivery_slots(product):
    return {card_id(code): (code, _generation(product, original))
            for original in (product or {}).get("cards", []) for code in card_versions(product, original)}


def _order_slot(order, slots):
    slot = slots.get(order["issued"])
    if slot and (order["generation"] is None or order["generation"] == slot[1]):
        return slot
    return None


def _revoke(db, oid):
    db.execute("""UPDATE gift_purchases SET revoked=1,code=NULL,instructions='',lease=NULL,expires=0,
        state=CASE WHEN state='reserved' THEN 'failed' ELSE state END WHERE id=?""", (oid,))
    db.execute("""DELETE FROM claims WHERE id=? AND EXISTS (
        SELECT 1 FROM gift_purchases WHERE id=? AND state='failed')""", (oid, oid))


def reconcile_gift_orders(group, products, folder=None):
    """Apply a complete, authoritative group catalog, including an explicitly empty one."""
    folder = folder or Path.home() / ".joker-cards"
    if not (folder / "claims.sqlite").is_file():
        return
    with _ledger(folder) as db:
        if callable(products):
            products = products()
        if not isinstance(products, dict):
            return
        _order_schema(db)
        db.row_factory = sqlite3.Row
        slots = {}
        for order in db.execute("""SELECT id,name,issued,generation FROM gift_purchases
                WHERE grp=? AND revoked=0 AND state NOT IN ('sent','failed')""", (group,)).fetchall():
            name = order["name"]
            if name not in slots:
                slots[name] = _delivery_slots(products.get(name))
            slot = _order_slot(order, slots[name])
            if slot is None:
                _revoke(db, order["id"])
            elif order["generation"] is None:
                db.execute("UPDATE gift_purchases SET generation=? WHERE id=?", (slot[1], order["id"]))


def _removed_message(oid):
    return f"订单对应的卡密已删除，无法发货或补发。如已付款，请联系管理员核对订单 {oid}。"


def _acquire(folder, group, user, name, source, current_product, address, steam, redelivery_only):
    operation = "gift-redelivery" if redelivery_only else "gift-shop"
    request = "joker-" + fingerprint(f"{operation}:{group}:{user}:{source}")[:32]
    with _ledger(folder) as db:
        db.row_factory = sqlite3.Row
        _order_schema(db)
        product = current_product()
        row = db.execute("""SELECT p.* FROM gift_messages m JOIN gift_purchases p ON p.id=m.purchase
            WHERE m.request=?""", (request,)).fetchone()
        if row is None:
            row = db.execute("""SELECT * FROM gift_purchases WHERE grp=? AND buyer=? AND name=?
                AND revoked=0 AND state NOT IN ('sent','failed')""", (group, user, name)).fetchone()
        if row is None and redelivery_only:
            row = db.execute("""SELECT * FROM gift_purchases WHERE grp=? AND buyer=? AND name=? AND revoked=1
                ORDER BY rowid DESC LIMIT 1""", (group, user, name)).fetchone()
        if row is not None and row["name"] != name:
            raise RconError("这条消息已关联其他商品，请重新发送指令。")
        if row is not None:
            db.execute("INSERT OR IGNORE INTO gift_messages VALUES (?,?)", (request, row["id"]))
            if row["revoked"]:
                return dict(row)
            if row["state"] not in ("sent", "failed"):
                slot = _order_slot(row, _delivery_slots(product))
                if slot is None:
                    _revoke(db, row["id"])
                    return {**dict(row), "revoked": True}
                if row["generation"] is None:
                    db.execute("UPDATE gift_purchases SET generation=? WHERE id=?", (slot[1], row["id"]))
                    row = {**dict(row), "generation": slot[1]}
        if redelivery_only:
            if row is None:
                raise RconError("你在本群没有该商品待补发的已付款订单。已发货的卡密可在机器人私聊中查看。")
            if row["state"] not in ("debit", "paid", "sent", "failed"):
                raise RconError("原订单尚未确认付款，请稍后再查或联系管理员核对。")
        if row is None:
            if not product:
                raise RconError("本群没有这个商品，发送「购买」查看商品和售价。")
            if not product.get("listed", True):
                raise RconError("该商品已下架。")
            if not any(listed_cards(product)):
                raise RconError("该商品暂无上架卡密。")
            price = product.get("price")
            if type(price) is not int or not 1 <= price <= MAX_BALANCE:
                raise RconError("商品信息无效，请管理员重新保存。")
            if not steam:
                raise RconError(f"请先私聊机器人发送 /绑定SteamID {group} 17位SteamID。")
            if not address:
                raise RconError("请管理员先配置本群的 RCON 经济连接。")
            used = used_card_slots(db, group, {name: product})
            for original in listed_cards(product):
                unit = card_id(original)
                if unit in used:
                    continue
                code = card_versions(product, original)[-1]
                issued = card_id(code)
                reserved = db.execute("""INSERT OR IGNORE INTO claims (id,steam,field,reward,card)
                    VALUES (?,?, 'gift_purchase', ?,?)""", (request, steam, -price, issued))
                if reserved.rowcount:
                    break
            else:
                raise RconError("该礼品卡已售完。")
            db.execute("""INSERT INTO gift_purchases
                (id,grp,buyer,name,price,usage,server,steam,issued,instructions,unit,generation,state)
                VALUES (?,?,?,?,?,'once',?,?,?,?,?,?,'reserved')""",
                (request, group, user, name, price, address, steam, issued,
                 product.get("instructions", ""), unit, _generation(product, original)))
            row = db.execute("SELECT * FROM gift_purchases WHERE id=?", (request,)).fetchone()
            db.execute("INSERT OR IGNORE INTO gift_messages VALUES (?,?)", (request, row["id"]))
        order = dict(row)
        if order["state"] in ("sent", "failed"):
            return order
        if order["state"] != "paid" and (order["server"] != address or (not redelivery_only and order["steam"] != steam)):
            raise RconError(f"原订单的绑定或经济连接已变更，请联系管理员核对 {order['id']}。")
        if (order["expires"] or 0) > time.time():
            # Commit the alias so a replay of this message cannot start a new purchase.
            order["state"] = "busy"
            return order
        order["lease"] = uuid4().hex
        db.execute("UPDATE gift_purchases SET lease=?,expires=? WHERE id=?",
                   (order["lease"], int(time.time()) + 180, order["id"]))
        return order


def _save(folder, order, state, balance=None):
    with _ledger(folder) as db:
        saved = db.execute("""UPDATE gift_purchases SET state=?, balance=COALESCE(?,balance),
            instructions=CASE WHEN ? IN ('sent','failed') THEN '' ELSE instructions END
            WHERE id=? AND lease=?""", (state, balance, state, order["id"], order["lease"]))
        if not saved.rowcount:
            revoked = db.execute("SELECT state FROM gift_purchases WHERE id=? AND revoked=1", (order["id"],)).fetchone()
            if not revoked:
                raise RconError("订单已由另一条请求接手，请稍后查看私聊。")
            if (revoked[0], state) not in (("debit", "failed"), ("debit", "paid"), ("paid", "sent")):
                raise RconError(_removed_message(order["id"]))
            # A payment or DM already in flight can complete after deletion. Record only its outcome.
            db.execute("UPDATE gift_purchases SET state=? WHERE id=?", (state, order["id"]))
        if state == "failed":
            db.execute("DELETE FROM claims WHERE id=?", (order["id"],))


def _unlock(folder, order):
    with _ledger(folder) as db:
        db.execute("UPDATE gift_purchases SET expires=0,lease=NULL WHERE id=? AND lease=?",
                   (order["id"], order["lease"]))


def _live_code(folder, order, current_product):
    slot = _order_slot(order, _delivery_slots(current_product()))
    if slot is None:
        with _ledger(folder) as db:
            _revoke(db, order["id"])
        raise RconError(_removed_message(order["id"]))
    return slot[0]


async def _charge(folder, order, channel, current_product):
    oid, steam, price = order["id"], order["steam"], order["price"]
    expected = order["balance"]
    result = None
    if order["state"] == "reserved":
        try:
            row = await channel.player(steam, writable="amount")
            expected = str(row.get("amount"))
            if not re.fullmatch(r"-?[0-9]{1,16}", expected) or abs(int(expected)) > MAX_BALANCE:
                raise RconError("熊币余额无效。")
            if int(expected) < price:
                raise RconError(f"熊币余额不足，该商品需要 {price} 熊币。")
        except RconError:
            await asyncio.to_thread(_save, folder, order, "failed")
            raise
        # Persist the exact expected balance before the first write. A restart
        # can reconstruct the identical request even if the response was lost.
        _live_code(folder, order, current_product)
        await asyncio.to_thread(_save, folder, order, "debit", expected)
    else:
        try:
            result = await channel.request("/requests", params={"requestId": oid})
        except RconError as exc:
            if str(exc) != "request_not_found":
                raise
    if result is None:
        _live_code(folder, order, current_product)
        body = {"requestId": oid, "steamId": steam, "expected": {"amount": expected},
                "fields": {"amount": int(expected) - price}}
        try:
            result = await channel.request("/player/update", body=body)
        except _WriteRejected as exc:
            if str(exc) != "request_id_conflict":
                await asyncio.to_thread(_save, folder, order, "failed")
            raise
        except RconError:
            # The debit may have succeeded. Query its receipt with the same ID.
            pass
    await _confirm_charge(folder, order, channel, expected, result)


async def _confirm_charge(folder, order, channel, expected, result=None):
    try:
        receipt = await channel.receipt(order["id"], order["steam"], result, action="购买礼品卡",
                                        expected_fields={"amount": int(expected) - order["price"]})
    except RconError as exc:
        if str(exc) in ("request_not_found", "receipt_missing", "result_unconfirmed"):
            raise RconError(f"扣款结果待确认，稍后可发送「补发礼品卡 {order['name']}」核对原订单。") from None
        raise
    if receipt.state == "failed":
        await asyncio.to_thread(_save, folder, order, "failed")
    if receipt.state != "succeeded":
        raise RconError(receipt.message)
    await asyncio.to_thread(_save, folder, order, "paid")


async def purchase(channel, group, user, steam, source, name, product, send_private, *, folder=None, redelivery_only=False,
                   current_product=None):
    if not source or str(source) == "0":
        raise RconError("无法识别本条消息，请重新发送原指令。")
    folder = folder or Path.home() / ".joker-cards"
    if current_product is None:
        current_product = lambda: product
    order = await asyncio.to_thread(_acquire, folder, group, user, name, source, current_product,
                                    channel.address if channel.enabled else "", steam, redelivery_only)
    if order["revoked"]:
        raise RconError(_removed_message(order["id"]))
    if order["state"] == "busy":
        return "这笔订单正在处理，请稍后查看私聊。"
    if order["state"] == "sent":
        return "这笔订单已发货，请查看机器人私聊。"
    if order["state"] == "failed":
        return "原订单扣款失败，如需购买请重新发送指令。"
    try:
        if order["state"] != "paid":
            try:
                if redelivery_only:
                    # A lost acknowledgement can be reconciled without issuing a balance write.
                    await _confirm_charge(folder, order, channel, order["balance"])
                else:
                    await _charge(folder, order, channel, current_product)
            except RconError as exc:
                raise RconError(f"{exc.user_message()} 订单 {order['id']}") from None
        code = _live_code(folder, order, current_product)
        instructions = order["instructions"] or "该历史商品尚未填写使用说明，请联系本群管理员。"
        instructions = render_card_text(instructions, code)
        message = (f"群 {group} · {name}\n"
                   f"已付 {order['price']} 熊币\n卡密：\n{code}\n使用说明：{instructions}")
        try:
            sent = await send_private(message)
        except Exception:
            sent = False
        if not sent:
            _live_code(folder, order, current_product)
            return f"已付款，卡密已为你保留。开启机器人私聊后，在本群发送「补发礼品卡 {name}」领取原卡。"
        await asyncio.to_thread(_save, folder, order, "sent")
        if redelivery_only:
            return f"「{name}」原卡已补发，请查看机器人私聊。"
        return f"已付 {order['price']} 熊币，「{name}」卡密已私发。"
    finally:
        await asyncio.to_thread(_unlock, folder, order)
