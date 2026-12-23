"""Durable, per-period ScumOps claims. Only card fingerprints enter the ledger."""
from datetime import date
from hashlib import sha256
from pathlib import Path
import sqlite3

from .rcon import RconError

LABELS = {"amount": "熊币", "coins": "金币", "fragments": "碎片"}


def fingerprint(value):
    return sha256(value.encode()).hexdigest()


def reserve(folder, group, order, steam, field, reward, inventory_text=None):
    folder.mkdir(exist_ok=True)
    if not str(group).isdecimal():
        raise RconError("群号无效")
    db = sqlite3.connect(folder / "claims.sqlite")
    try:
        with db:
            db.execute("""CREATE TABLE IF NOT EXISTS claims (
                id TEXT PRIMARY KEY, steam TEXT, field TEXT, reward INTEGER, card TEXT UNIQUE)""")
            db.execute("BEGIN IMMEDIATE")
            prior = db.execute("SELECT steam,field,reward FROM claims WHERE id=?", (order,)).fetchone()
            if prior:
                if prior != (steam, field, reward):
                    raise RconError(f"本期已有不同的发放记录，请核对 {order}")
                return True, None
            card = None
            if field == "card":
                from io import StringIO
                source = StringIO(inventory_text) if inventory_text is not None else (folder / f"{group}.txt").open(encoding="utf-8-sig")
                with source as inventory:
                    for line in inventory:
                        candidate = line.strip()
                        if not candidate or len(candidate) > 255:
                            continue
                        if not db.execute("SELECT 1 FROM claims WHERE card=?", (fingerprint(candidate),)).fetchone():
                            card = candidate
                            break
                if not card:
                    raise RconError("礼品卡已用完，请联系管理员补充库存")
            db.execute("INSERT INTO claims VALUES(?,?,?,?,?)",
                       (order, steam, field, reward, fingerprint(card) if card else None))
            return False, card
    finally:
        db.close()


async def deliver(channel, group, user, steam, preview, schedule, field, folder=None, inventory_text=None):
    day = date.fromisoformat(preview["sign_date"])
    period = day.isoformat()
    if schedule == "weekly":
        period = day.strftime("%G-W%V")
    elif schedule == "monthly":
        period = period[:7]
    key = f"{channel.address}:{group}:{user}:{preview['profile_id']}:{period}"
    order = "joker-" + fingerprint(key)[:32]
    reward = int(preview["reward"])
    body = {"steamId": steam, "requestId": order}
    if field == "card":
        if not channel.allows("redeem"):
            raise RconError("请先在 RCON 通联中开启礼品卡兑换")
        await channel.player(steam)
        path = "/gift-card/redeem"
        description = "礼品卡已兑现"
    elif field in LABELS:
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
    try:
        prior, card = reserve(folder or Path.home() / ".joker-cards", group, order, steam, field, reward, inventory_text)
    except sqlite3.Error:
        raise RconError("发放记录暂不可用，请稍后重试") from None
    if card:
        body["cardValue"] = card
    try:
        response = None if prior else await channel.request(path, body=body)
        status = await channel.receipt(order, steam, response)
    except RconError as exc:
        raise RconError(f"奖励待核对（{exc}），流水 {order}。再次签到将查询原流水。") from None
    if status != "已完成":
        raise RconError(f"{status} · 流水 {order}")
    if prior:
        return f"已核对本期原奖励 · 流水 {order}"
    return f"{description} · 流水 {order}"
