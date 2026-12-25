"""Match catalog entries to the execution client's purchase ledger."""
from contextlib import closing
from hashlib import sha256
import json
from pathlib import Path
import re
import sqlite3


_CARD_TOKEN = re.compile(r"\{卡密\}|(?<!\S)卡密(?!\S)")


def render_card_text(template: str, code: str) -> str:
    """Substitute the literal code once per placeholder, including legacy command arguments."""
    return _CARD_TOKEN.sub(lambda match: code, template)


def card_id(code):
    return sha256(code.encode("utf-8")).hexdigest()


def card_versions(product, original):
    details = product.get("card_details", {}).get(original, {})
    return [original, *details.get("replacements", [])]


def listed_cards(product):
    """Yield slots enabled for new orders, including catalogs predating shelf controls."""
    if product.get("listed", True):
        details = product.get("card_details", {})
        for original in product["cards"]:
            if details.get(original, {}).get("listed", True):
                yield original


def catalog_id(products):
    rows = sorted((name, original, card_versions(row, original)[-1])
                  for name, row in products.items() for original in row["cards"])
    return card_id(json.dumps(rows, ensure_ascii=False, separators=(",", ":")))


def used_card_slots(db, group, products):
    """Match issued codes and stable slot IDs in the caller's ledger transaction."""
    units = {}
    for product in products.values():
        for original in product["cards"]:
            identity = card_id(original)
            units[identity] = identity
            for replacement in product.get("card_details", {}).get(original, {}).get("replacements", []):
                units[card_id(replacement)] = identity
    used = {}
    if not units:
        return used
    columns = {row[1] for row in db.execute("PRAGMA table_info(gift_purchases)")}
    if not columns and not db.execute("PRAGMA table_info(claims)").fetchone():
        return used
    keys = list(units)
    for offset in range(0, len(keys), 250):
        batch = keys[offset:offset + 250]
        marks = ",".join("?" for _ in batch)
        if not columns:
            for (issued,) in db.execute(f"SELECT card FROM claims WHERE card IN ({marks})", batch):
                used[units[issued]] = ["unavailable", ""]
            continue
        slot = "p.unit" if "unit" in columns else "NULL"
        state = "CASE WHEN p.revoked=1 THEN 'revoked' ELSE p.state END" if "revoked" in columns else "p.state"
        issued_column = "COALESCE(c.card,p.issued)" if "issued" in columns else "c.card"
        sql = f"""SELECT p.grp,{state},{issued_column},{slot} FROM claims c
            LEFT JOIN gift_purchases p ON p.id=c.id WHERE c.card IN ({marks})"""
        args = batch
        if "unit" in columns:
            match = f"p.unit IN ({marks})"
            args = batch + batch
            if "issued" in columns:
                match += f" OR p.issued IN ({marks})"
                args += batch
            sql += f""" UNION ALL SELECT p.grp,{state},{issued_column},p.unit FROM gift_purchases p
                LEFT JOIN claims c ON c.id=p.id WHERE ({match}) AND p.state != 'failed'"""
        for grp, state, issued, unit in db.execute(sql, args):
            status = {"sent": "sold", "paid": "paid"}.get(state, "reserved")
            local = issued and grp is not None and str(grp) == str(group) and state not in ("failed", "revoked")
            for key in (unit, issued):
                if key in units:
                    used[units[key]] = [status, issued] if local else ["unavailable", ""]
    return used


def purchase_report(group, products, folder=None):
    """Report only identities and states for cards present in this group's catalog."""
    report = {"catalog": catalog_id(products), "used": {}}
    path = (folder or Path.home() / ".joker-cards") / "claims.sqlite"
    if not products or not path.exists():
        return report
    with closing(sqlite3.connect(path.resolve().as_uri() + "?mode=ro", uri=True)) as db:
        db.execute("BEGIN")
        report["used"] = used_card_slots(db, group, products)
    return report
