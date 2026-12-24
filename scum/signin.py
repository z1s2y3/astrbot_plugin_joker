"""Reserve sign-in rewards and deliver game activation codes privately."""
import asyncio
from contextlib import closing, contextmanager
from datetime import date
from hashlib import sha256
import logging
from pathlib import Path
import sqlite3
import time

from .rcon import RconError, RconReceipt

logger = logging.getLogger(__name__)

LABELS = {"amount": "熊币", "coins": "金币", "fragments": "碎片"}


def fingerprint(value):
    return sha256(value.encode()).hexdigest()


@contextmanager
def _ledger(folder):
    folder.mkdir(exist_ok=True)
    try:
        with closing(sqlite3.connect(folder / "claims.sqlite")) as db, db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("""CREATE TABLE IF NOT EXISTS claims (
                id TEXT PRIMARY KEY, steam TEXT, field TEXT, reward INTEGER, card TEXT UNIQUE)""")
            db.execute("""CREATE TABLE IF NOT EXISTS private_cards (
                id TEXT PRIMARY KEY, pending_code TEXT, sending_until INTEGER NOT NULL)""")
            yield db
    except sqlite3.Error:
        raise RconError("发放记录暂不可用，请稍后重试") from None


def _claim_period(preview, schedule):
    day = date.fromisoformat(preview["sign_date"])
    if schedule == "weekly":
        return day.strftime("%G-W%V")
    if schedule == "monthly":
        return day.strftime("%Y-%m")
    return day.isoformat()


def _card_order(group, user, preview, period):
    return "card-" + fingerprint(f"{group}:{user}:{preview['profile_id']}:{period}")[:32]


def _reserve_private_card(folder, order, previous_order, group, inventory):
    # A pending code survives stock edits and failed private sends. A completed
    # claim retains only its fingerprint. Pre-upgrade claims may be redeemed.
    with _ledger(folder) as db:
        row = db.execute("SELECT pending_code, sending_until FROM private_cards WHERE id=?", (order,)).fetchone()
        now = int(time.time())
        lease = now + 120
        if row:
            card, sending_until = row
            if card is None:
                return None, 0
            if sending_until > now:
                raise RconError("卡密正在私聊发放，请稍后再试。")
            db.execute("UPDATE private_cards SET sending_until=? WHERE id=?", (lease, order))
            return card, lease
        if db.execute("SELECT 1 FROM claims WHERE id=?", (previous_order,)).fetchone():
            logger.warning("旧版签到奖励待核对 group=%s order=%s", group, previous_order)
            raise RconError("本期已有旧版服务器奖励记录，请联系管理员核对。")
        if inventory is None:
            try:
                inventory = (folder / f"{group}.txt").read_text(encoding="utf-8-sig")
            except FileNotFoundError:
                inventory = ""
        for line in inventory.splitlines():
            card = line.strip()
            if not card or len(card) > 255 or not card.isprintable():
                continue
            saved = db.execute(
                "INSERT OR IGNORE INTO claims (id, steam, field, reward, card) VALUES (?, '', 'private_card', 1, ?)",
                (order, fingerprint(card)),
            )
            if saved.rowcount:
                db.execute("INSERT INTO private_cards VALUES (?, ?, ?)", (order, card, lease))
                return card, lease
        raise RconError("本群游戏激活卡密已发完，请联系管理员补充库存。")


def _finish_private_card(folder, order, lease, sent):
    with _ledger(folder) as db:
        db.execute("""UPDATE private_cards SET sending_until=0,
                   pending_code=CASE WHEN ? THEN NULL ELSE pending_code END
                   WHERE id=? AND sending_until=?""", (sent, order, lease))


async def deliver_card(channel, group, user, preview, schedule, send_private, *, inventory_text=None, folder=None):
    if not str(group).isdecimal() or not str(user).isdecimal():
        raise RconError("群号或收件人无效")
    folder = folder or Path.home() / ".joker-cards"
    period = _claim_period(preview, schedule)
    order = _card_order(group, user, preview, period)
    old_key = f"{channel.address}:{group}:{user}:{preview['profile_id']}:{period}"
    card, lease = await asyncio.to_thread(
        _reserve_private_card, folder, order, "joker-" + fingerprint(old_key)[:32], group, inventory_text,
    )
    if card is None:
        return "本期卡密已私聊发放，请查看机器人私聊并到游戏内激活。"
    sent = False
    try:
        sent = await send_private(f"群 {group} 的签到奖励\n游戏激活卡密\n{card}\n\n请登录对应游戏服，使用上方卡密激活。")
    except Exception:
        raise RconError("卡密已为你保留。请开启与机器人的私聊，在本期内重试签到。") from None
    finally:
        await asyncio.to_thread(_finish_private_card, folder, order, lease, bool(sent))
    if not sent:
        raise RconError("卡密已为你保留。请开启与机器人的私聊，在本期内重试签到。")
    return "游戏激活卡密已私聊发送，请到游戏内激活。"


async def deliver(channel, group, user, steam, preview, schedule, field, folder=None, inventory_text=None):
    period = _claim_period(preview, schedule)
    key = f"{channel.address}:{group}:{user}:{preview['profile_id']}:{period}"
    order = "joker-" + fingerprint(key)[:32]
    reward = int(preview["reward"])
    body = {"steamId": steam, "requestId": order}
    if field in LABELS:
        row = await channel.player(steam, writable=field)
        old = str(row.get(field))
        if not old.isdecimal() or reward < 0 or int(old) + reward > 9007199254740991:
            raise RconError("服务器余额或奖励数值无效")
        body.update(expected={field: old}, fields={field: int(old) + reward})
        path = "/player/update"
        description = f"{LABELS[field]} +{reward}"
        if not reward:
            return description
    else:
        raise RconError("未识别的签到奖励")
    with _ledger(folder or Path.home() / ".joker-cards") as db:
        card_order = _card_order(group, user, preview, period)
        if db.execute("SELECT 1 FROM private_cards WHERE id=?", (card_order,)).fetchone():
            raise RconError("本期已预留游戏激活卡密，请核对原发放记录。")
        prior = db.execute("SELECT steam,field,reward FROM claims WHERE id=?", (order,)).fetchone()
        if prior and prior != (steam, field, reward):
            logger.warning("签到奖励记录冲突 group=%s user=%s order=%s", group, user, order)
            raise RconError("本期已有不同的发放记录，请联系管理员核对。")
        if not prior:
            db.execute("INSERT INTO claims (id, steam, field, reward) VALUES (?, ?, ?, ?)", (order, steam, field, reward))
    try:
        response = None if prior else await channel.request(path, body=body)
        receipt = await channel.receipt(order, steam, response, action="签到奖励发放")
    except RconError as exc:
        logger.warning("签到奖励待核对 group=%s user=%s order=%s error=%s", group, user, order, exc)
        raise RconError(f"签到奖励待核对。{exc.user_message()}再次签到将查询原记录。") from None
    if receipt.state != "succeeded":
        logger.warning("签到奖励未完成 group=%s user=%s %s", group, user, receipt.log_detail())
        raise RconError(receipt.message)
    return RconReceipt(order, receipt.state, "已核对本期原奖励" if prior else description)
