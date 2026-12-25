"""Reserve RCON sign-in rewards and maintain the shared delivery ledger."""
from contextlib import closing, contextmanager
from datetime import date
from hashlib import sha256
import logging
from pathlib import Path
import sqlite3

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


def _generation_key(key, preview):
    generation = preview.get("reward_generation")
    return f"{key}:reset:{generation}" if generation else key


def clear_legacy_card_data(folder=None):
    """Remove retired sign-in codes, preserving purchases and currency receipts."""
    folder = folder or Path.home() / ".joker-cards"
    if (folder / "claims.sqlite").is_file():
        with _ledger(folder) as db:
            db.execute("DROP TABLE IF EXISTS private_cards")
            db.execute("DELETE FROM claims WHERE field IN ('private_card', 'card')")
    for path in folder.glob("*.txt"):
        if path.stem.isascii() and path.stem.isdecimal() and path.is_file():
            path.unlink(missing_ok=True)


async def deliver(channel, group, user, steam, preview, schedule, field, folder=None):
    period = _claim_period(preview, schedule)
    key = f"{channel.address}:{group}:{user}:{preview['profile_id']}:{period}"
    order = "joker-" + fingerprint(_generation_key(key, preview))[:32]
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
        # The previous default game command used an empty profile in its receipt key.
        # Reconcile an existing server payout when switching commands mid-period.
        if preview["profile_id"] == "~rcon" and not preview.get("reward_generation"):
            old_order = "joker-" + fingerprint(f"{channel.address}:{group}:{user}::{period}")[:32]
            if db.execute("SELECT 1 FROM claims WHERE id=? AND field IN ('amount','coins','fragments')", (old_order,)).fetchone():
                order = old_order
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
