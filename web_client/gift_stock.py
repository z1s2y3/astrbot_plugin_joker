"""Normalize, store, and display per-group gift-card inventories."""

from __future__ import annotations

import json
import time
from copy import deepcopy
from uuid import uuid4

from cryptography.fernet import InvalidToken

from .pagination import pagination_metadata
from .portal_secrets import _fernet

try:
    from ..scum.gift_inventory import card_id, card_versions, catalog_id, listed_cards, purchase_report, render_card_text
except ImportError:
    from scum.gift_inventory import card_id, card_versions, catalog_id, listed_cards, purchase_report, render_card_text

FORM_FIELDS = ("product_action", "product_name", "product_price", "product_instructions",
               "product_description", "listing", "card_input", "card_note", "card_id", "card_version", "card_code",
               "delete_version", "selected_cards")
INVENTORY_PAGE_SIZE = 30
MAX_CARD_LENGTH = 255
MAX_STOCK_BYTES = 64_000
MAX_INSTRUCTIONS_LENGTH = 1000


def _decrypt_stock(value: object) -> str:
    if not isinstance(value, str):
        raise ValueError("已保存的礼品卡卡池无法读取，请检查加密配置后重试。")
    try:
        return _fernet().decrypt(value.encode("ascii")).decode("utf-8")
    except (InvalidToken, UnicodeError, ValueError) as exc:
        raise ValueError("已保存的礼品卡卡池无法读取，请检查加密配置后重试。") from exc


def _delete_version(record):
    return card_id(json.dumps(record, ensure_ascii=False, sort_keys=True, separators=(",", ":")))


def _card_row(product, original, report, confirmed):
    details = product.get("card_details", {}).get(original, {})
    versions = card_versions(product, original)
    key = card_id(original)
    status, issued = (report or {}).get("used", {}).get(key, ("available" if confirmed else "unknown", ""))
    # If an edit raced a purchase on Windows, show the code actually reserved.
    code = next((value for value in versions if issued and card_id(value) == issued), versions[-1])
    note = details.get("note", "")
    revision = card_id(json.dumps([versions, note], ensure_ascii=False))
    return {"id": key, "code": code, "version": revision, "note": note,
            "delete_version": _delete_version([product.get("instance_id"), original, details]),
            "note_text": render_card_text(note, code) if note else code,
            "uploaded_at": details.get("uploaded_at", 0), "status": status,
            "listed": product.get("listed", True) and details.get("listed", True)}


def _product_info(name, row):
    return {"name": name, "price": row["price"], "usage": row["usage"], "instructions": row.get("instructions", ""),
            "description": row.get("description", ""), "count": len(row["cards"]), "listed": row.get("listed", True)}


def _available_count(product, used, confirmed):
    available = 0
    for original in listed_cards(product):
        receipt = used.get(card_id(original)) if used else None
        status = receipt[0] if receipt else ("available" if confirmed else "unknown")
        if status == "unknown":
            return None
        if status == "available":
            available += 1
    return available


def inventory_page(stock, report, selected, shelf, page, *, include_catalog):
    products = _products(stock)
    selected = selected if selected in products else ""
    confirmed = bool(report and report.get("catalog") == catalog_id(products))
    used = (report or {}).get("used", {})
    items = []
    counts = {"all": 0, "on": 0, "off": 0}
    matches = []
    for name, product in products.items():
        item = _product_info(name, product)
        items.append(item)
        if include_catalog:
            item["delete_version"] = _delete_version([name, product])
            item["available"] = _available_count(product, used, confirmed)
        if selected and name != selected:
            continue
        details = product.get("card_details", {})
        counts["all"] += item["count"]
        for original in reversed(product["cards"]):
            detail = details.get(original, {})
            state = "on" if item["listed"] and detail.get("listed", True) else "off"
            counts[state] += 1
            if shelf == "all" or shelf == state:
                matches.append((detail.get("uploaded_at", 0), original, product, item))

    # Keep insertion order for ties. Only this page needs display text and edit/delete versions.
    matches.sort(key=lambda entry: entry[0], reverse=True)
    current = pagination_metadata(len(matches), page, INVENTORY_PAGE_SIZE)["page"]
    offset = (current - 1) * INVENTORY_PAGE_SIZE
    rows = [{**_card_row(product, original, report, confirmed), "product": item}
            for _, original, product, item in matches[offset:offset + INVENTORY_PAGE_SIZE]]
    return items, selected, counts, rows


def stock_summary(stock: object, *, include_cards: bool = False, report=None) -> dict:
    """Expose individual codes and internal notes only in the authorized inventory."""
    products = _products(stock)
    confirmed = bool(report and include_cards and report.get("catalog") == catalog_id(products))
    items = []
    for name, row in products.items():
        item = _product_info(name, row)
        if include_cards:
            rows = [_card_row(row, original, report, confirmed) for original in reversed(row["cards"])]
            item["delete_version"] = _delete_version([name, row])
            item["rows"] = rows
            listed = [card["status"] for card in rows if card["listed"]]
            item["available"] = None if "unknown" in listed else listed.count("available")
        items.append(item)
    return {"product_summary": items}


def _products(stock):
    if not isinstance(stock, dict):
        return {}
    if stock.get("catalog_cipher"):
        rows = json.loads(_decrypt_stock(stock["catalog_cipher"]))
    else:
        rows = stock.get("products", {})
    if not isinstance(rows, dict):
        raise ValueError("商品目录格式无效")
    for name, row in rows.items():
        if not isinstance(row, dict) or not isinstance(row.get("cards"), list):
            raise ValueError("商品卡池格式无效")
        _validate_product(name, row.get("price"))
        if any(not isinstance(card, str) for card in row["cards"]):
            raise ValueError("商品卡密格式无效")
        details = row.get("card_details", {})
        if (not isinstance(details, dict) or type(row.get("listed", True)) is not bool
                or any(not isinstance(row.get(field, ""), str) for field in ("description", "instructions"))):
            raise ValueError("商品详情格式无效")
        for detail in details.values():
            if not isinstance(detail, dict) or type(detail.get("listed", True)) is not bool:
                raise ValueError("卡密详情格式无效")
            uploaded_at = detail.get("uploaded_at", 0)
            versions = detail.get("replacements", [])
            if (type(uploaded_at) is not int or uploaded_at < 0 or not isinstance(detail.get("note", ""), str)
                    or not isinstance(versions, list) or any(not isinstance(code, str) for code in versions)):
                raise ValueError("卡密详情格式无效")
    # Older execution clients still require the wire field when reading a catalog.
    return {name: row if row.get("usage") == "once" else dict(row, usage="once") for name, row in rows.items()}


def _validate_product(name, price):
    if not isinstance(name, str) or not name.strip() or len(name) > 48 or not name.isprintable():
        raise ValueError("请填写 1 至 48 个可打印字符的商品名")
    if type(price) is not int or not 1 <= price <= 9007199254740991:
        raise ValueError("熊币售价必须为正整数，且在服务器支持范围内")


def store_stock(values: object, old: object, *, encrypt=True) -> dict:
    """Serialize only the paid catalog and its assigned execution client."""
    values = values if isinstance(values, dict) else {}
    old = old if isinstance(old, dict) else {}
    products = _products(values if "products" in values or "catalog_cipher" in values else old)
    result = {}
    owner = values.get("shop_client") or old.get("shop_client")
    if owner:
        result["shop_client"] = owner
    if products and encrypt:
        raw = json.dumps(products, ensure_ascii=False, separators=(",", ":"))
        previous = old.get("catalog_cipher")
        if previous and _decrypt_stock(previous) == raw:
            result["catalog_cipher"] = previous
        else:
            result["catalog_cipher"] = _fernet().encrypt(raw.encode()).decode("ascii")
    elif owner or products:
        if encrypt:
            result["catalog_cipher"] = ""
        else:
            result["products"] = deepcopy(products)
    return result


def _text(value, label, limit, *, required=False):
    value = value.replace("\r\n", "\n").strip()
    if ((required and not value) or len(value) > limit
            or any(not ch.isprintable() and ch != "\n" for ch in value)):
        raise ValueError(f"请检查{label}，最多 {limit} 字" + ("，不能为空" if required else ""))
    return value


def _product_values(name, values):
    try:
        price = int(values["product_price"])
    except (ValueError, TypeError):
        raise ValueError("请填写熊币售价（正整数）") from None
    _validate_product(name, price)
    return {"price": price, "usage": "once",
            "instructions": _text(values.get("product_instructions", ""), "使用说明", MAX_INSTRUCTIONS_LENGTH, required=True),
            "description": _text(values.get("product_description", ""), "商品介绍", 500)}


def _listing(value):
    if value not in ("on", "off"):
        raise ValueError("请选择上架或下架")
    return value == "on"


def _upload_cards(product, products, values):
    current = {card_versions(product, code)[-1] for code in product["cards"]}
    occupied = {v for row in products.values() for code in row["cards"] for v in card_versions(row, code)}
    details = product.setdefault("card_details", {})
    listed = _listing(values.get("listing") or "on")
    now = int(time.time())
    batch = product.get("last_batch", 0) + 1
    added = skipped = 0
    for number, line in enumerate(values["card_input"].splitlines(), start=1):
        code = line.strip()
        if not code:
            continue
        if len(code) > MAX_CARD_LENGTH or not code.isprintable():
            raise ValueError(f"第 {number} 行卡密无效，每张最多 {MAX_CARD_LENGTH} 个可打印字符。")
        if code in current:
            skipped += 1
            continue
        if code in occupied:
            raise ValueError(f"第 {number} 行卡密已被其他商品使用或已被替换，请检查后重新上传。")
        current.add(code)
        product["cards"].append(code)
        details[code] = {"uploaded_at": now, "listed": listed, "batch": batch}
        added += 1
    if not (added or skipped):
        raise ValueError("请粘贴卡密或上传 UTF-8 文本，每行一张")
    if added:
        product["last_batch"] = batch
    return added, skipped


def _delete_cards(products, selection):
    if not isinstance(selection, list) or not 1 <= len(selection) <= INVENTORY_PAGE_SIZE:
        raise ValueError(f"请勾选 1 至 {INVENTORY_PAGE_SIZE} 张卡密。")
    by_product = {}
    for entry in selection:
        if not isinstance(entry, (list, tuple)) or len(entry) != 3 or not all(isinstance(item, str) and item for item in entry):
            raise ValueError("卡密选择无效，请重新勾选。")
        name, key, version = entry
        versions = by_product.setdefault(name, {})
        if key in versions:
            raise ValueError("选择中含有重复卡密，请重新勾选。")
        versions[key] = version
    for name, versions in by_product.items():
        product = products.get(name)
        if product is None:
            raise ValueError("商品已移除，请刷新库存。")
        details = product.get("card_details", {})
        remaining = []
        for code in product["cards"]:
            version = versions.pop(card_id(code), None)
            if version is None:
                remaining.append(code)
                continue
            if version != _delete_version([product.get("instance_id"), code, details.get(code, {})]):
                raise ValueError("所选卡密已变更，请刷新库存后重新确认删除。")
            details.pop(code, None)
        if versions:
            raise ValueError("所选卡密已移除，请刷新库存。")
        product["cards"] = remaining


def _edit_card(product, products, values, report):
    original = next((code for code in product["cards"] if card_id(code) == values["card_id"]), None)
    if original is None:
        raise ValueError("卡密已移除，请刷新库存")
    if values["product_action"] == "card_listing":
        listed = _listing(values.get("listing"))
        if listed and not product.get("listed", True):
            raise ValueError("请先在「商品设置」中上架该商品")
        product.setdefault("card_details", {}).setdefault(original, {})["listed"] = listed
        return
    confirmed = bool(report and report.get("catalog") == catalog_id(products))
    row = _card_row(product, original, report, confirmed)
    if row["version"] != values["card_version"]:
        raise ValueError("这张卡密已被修改，请刷新后再编辑")
    note = _text(values.get("card_note", ""), "备注", 300)
    code = values.get("card_code", "").strip()
    if not code or not code.isprintable() or len(code) > MAX_CARD_LENGTH:
        raise ValueError("请填写一张有效卡密，最多 255 个可打印字符")
    details = product.setdefault("card_details", {}).setdefault(original, {})
    if code != row["code"]:
        if row["status"] != "available":
            raise ValueError("执行端确认未售出后才能更换卡密")
        if any(code in card_versions(item, old) for item in products.values() for old in item["cards"]):
            raise ValueError("该卡密已存在或已被替换")
        details.setdefault("replacements", []).append(code)
    details["note"] = note


def edit_product(stock, values, *, encrypt, client_id, report=None, import_result=None):
    name = values["product_name"].strip()
    products = deepcopy(_products(stock))
    action = values["product_action"]
    counts = None
    product = products.get(name)
    if action == "create" and product is not None:
        raise ValueError("商品已存在，请在该商品旁点击「补货」")
    if product is None and action not in ("create", "save", "delete_cards"):
        raise ValueError("商品不存在，请刷新库存")
    if action == "delete_product":
        if values.get("delete_version") != _delete_version([name, product]):
            raise ValueError("商品资料或库存已变更，请刷新后重新确认删除。")
        del products[name]
    elif action in ("delete_card", "delete_cards"):
        selection = ([(name, values.get("card_id"), values.get("delete_version"))]
                     if action == "delete_card" else values.get("selected_cards"))
        _delete_cards(products, selection)
    elif action in ("product_listing", "remove"):
        # Old open tabs post 'remove' for the button labelled 下架.
        product["listed"] = False if action == "remove" else _listing(values.get("listing"))
    elif action in ("save", "create", "product", "upload", "card", "card_listing"):
        is_new = product is None
        if is_new:
            product = products[name] = {"cards": [], "instance_id": uuid4().hex}
        if action in ("save", "create", "product"):
            settings = _product_values(name, values)
            if action == "save" and not is_new:  # Forms opened before the upgrade.
                settings.pop("description")
            product.update(settings)
        has_cards = bool(values.get("card_input", "").strip())
        if action == "upload" or (action in ("create", "save") and has_cards):
            counts = _upload_cards(product, products, values)
        if action in ("card", "card_listing"):
            _edit_card(product, products, values, report)
        stock_size = sum(len(v.encode()) + 1 for p in products.values() for c in p["cards"] for v in card_versions(p, c))
        if stock_size > MAX_STOCK_BYTES or len(json.dumps(products, ensure_ascii=False).encode()) > 1_000_000:
            raise ValueError("本群卡密最多 64 KB，含商品说明和备注的目录最多 1 MB")
    else:
        raise ValueError("未知礼品卡商品操作")
    updated = dict(stock, products=products, shop_client=stock.get("shop_client") or client_id)
    updated.pop("catalog_cipher", None)
    stored = store_stock(updated, stock, encrypt=encrypt)
    if import_result is not None and counts is not None:
        added, skipped = counts
        import_result.update(added=added, skipped=skipped)
    return stored
