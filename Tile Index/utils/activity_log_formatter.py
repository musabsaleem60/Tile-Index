import json

from utils.currency import format_currency

CATEGORY_RULES = (
    ("Returns", ("return", "refund", "settlement")),
    ("Stock", ("stock", "inventory")),
    ("Pricing", ("rate", "price", "tile size")),
    ("Users", ("user", "password")),
    ("Sales", ("invoice", "payment", "sale", "void", "remarks")),
)

def activity_category(activity) -> str:
    stored = getattr(activity, "event_category", None)
    if stored:
        return stored
    action = (getattr(activity, "action_type", "") or "").lower()
    if "login" in action or "logout" in action or action == "access" or action.startswith("access "):
        return "Access"
    for category, markers in CATEGORY_RULES:
        if any(marker in action for marker in markers):
            return category
    return "Catalogue"

def activity_reference(activity) -> str:
    data = _parse_details(getattr(activity, "action_details", None)) or {}
    return str(data.get("return_number") or data.get("invoice_number") or data.get("item_code") or
               data.get("sku") or data.get("dc_number") or data.get("product_name") or
               data.get("accessory_name") or data.get("name") or "")

def activity_summary(activity) -> str:
    lines = format_activity_details(activity).splitlines()
    return lines[0] if lines else ""

def raw_activity_json(activity) -> str:
    raw = getattr(activity, "action_details", None)
    parsed = _parse_details(raw)
    return raw or "" if parsed is None else json.dumps(parsed, ensure_ascii=False, indent=2, sort_keys=True)


def format_activity_details(activity) -> str:
    action = getattr(activity, "action_type", "") or ""
    data = _parse_details(getattr(activity, "action_details", None))
    if data is None:
        return getattr(activity, "action_details", None) or ""

    if action in {"Stock IN", "Stock OUT"}:
        return _format_tile_stock(data, include_reason=action == "Stock OUT")
    if action in {"Accessory Stock IN", "Accessory Stock OUT"}:
        return _format_accessory_stock(data, include_reason=action == "Accessory Stock OUT")
    if action in {"Loose Pcs Stock IN", "Loose Pcs Stock OUT", "Master Sanitary Stock IN", "Master Sanitary Stock OUT"}:
        return _join_sentences([
            f"{data.get('name')} | {data.get('quantity')} pieces",
            f"Reason: {data.get('reason')}" if data.get('reason') else None,
            f"DC# {data.get('dc_number')}" if data.get('dc_number') else None,
        ])
    if action == "Master Sanitary Price Updated":
        previous = data.get("old_price")
        return _join_sentences([
            f"{data.get('name')}: {format_currency(previous) if previous is not None else 'No price set'} -> {format_currency(data.get('new_price'))}",
        ])
    if action in {"Loose Pcs Added", "Loose Pcs Edited", "Loose Pcs Deleted", "Master Sanitary Added", "Master Sanitary Edited", "Master Sanitary Deleted"}:
        return _join_sentences([
            f"{action}: {data.get('name')} - {data.get('color') or data.get('size')}",
            _money("Price", data.get('price', (data.get('after') or {}).get('price')))
            if data.get('price', (data.get('after') or {}).get('price')) is not None else None,
        ])
    if action in {"Loose Pcs Sold", "Loose Pcs Sale Voided", "Loose Pcs Returned", "Master Sanitary Sold", "Master Sanitary Sale Voided", "Master Sanitary Returned", "Master Sanitary Exchanged"}:
        return _join_sentences([
            f"{action}: {data.get('name')} | {data.get('quantity')} pieces",
            f"Invoice: {data.get('invoice_number')}" if data.get('invoice_number') else None,
            f"Return: {data.get('return_number')}" if data.get('return_number') else None,
        ])
    if action == "Invoice Created":
        return _join_sentences([
            f"Invoice {data.get('invoice_number')}" if data.get("invoice_number") else None,
            f"Customer: {data.get('customer_name')}" if data.get("customer_name") else None,
            _money("Total", data.get("grand_total")),
        ])
    if action == "Invoice Voided":
        return _join_sentences([
            f"Voided invoice {data.get('invoice_number')}" if data.get("invoice_number") else None,
            _money("Total", data.get("grand_total")),
            f"Reason: {data.get('reason')}" if data.get("reason") else None,
        ])
    if action == "Invoice Payment Recorded":
        return _join_sentences([
            f"Payment for invoice {data.get('invoice_number')}" if data.get("invoice_number") else "Invoice payment",
            _money("Amount", data.get("amount")),
            f"Date: {data.get('payment_date')}" if data.get("payment_date") else None,
            f"Method: {data.get('method')}" if data.get("method") else None,
        ])
    if action == "Invoice Remarks Updated":
        return _join_sentences([
            f"Remarks updated for invoice {data.get('invoice_number')}" if data.get("invoice_number") else "Invoice remarks updated",
            f"Old: {data.get('old_remarks')}" if data.get("old_remarks") else "Old: empty",
            f"New: {data.get('new_remarks')}" if data.get("new_remarks") else "New: empty",
        ])
    if action == "Invoice Return Processed":
        returned = data.get("returned_items") or []
        exchanged = data.get("exchange_items") or []
        lines = [
            f"Return {data.get('return_number')} against invoice {data.get('invoice_number')}",
            *[f"Returned: {row.get('description')} | {_quantity(row)} | {format_currency(row.get('value', 0))}" for row in returned],
            *[f"Exchange: {row.get('description')} | {_quantity(row)} | {format_currency(row.get('value', 0))}" for row in exchanged],
            _money("Returned value", data.get("returned_value")),
            _money("Exchange value", data.get("exchange_value")),
            _money("Difference", data.get("difference_amount")),
            f"Reason: {data.get('reason')}" if data.get("reason") else None,
        ]
        settlement = data.get("settlement") or {}
        if settlement:
            lines.append(f"Settlement: {settlement.get('direction')} | {format_currency(settlement.get('amount', 0))} | {settlement.get('method') or 'unspecified'}")
        return _join_sentences(lines)
    if action == "Return Settlement Recorded":
        return _join_sentences([
            f"Settlement for return {data.get('return_number')}",
            f"Direction: {data.get('direction')}" if data.get("direction") else None,
            _money("Amount", data.get("amount")),
            f"Method: {data.get('method')}" if data.get("method") else None,
            f"Date: {data.get('settlement_date')}" if data.get("settlement_date") else None,
        ])
    if action == "Cross-Branch Sale":
        return _join_sentences([
            data.get("description"),
            f"Sold by {data.get('selling_branch')}" if data.get("selling_branch") else None,
            f"Source: {data.get('source_branch')}" if data.get("source_branch") else None,
            _quantity(data),
        ])
    if action in {"Product Added", "Product Edited"}:
        name = data.get("name") or data.get("product_name")
        size = data.get("tile_size")
        old_size = data.get("old_tile_size")
        new_size = data.get("new_tile_size")
        return _join_sentences([
            f"{name} - {size}" if name and size else name or size,
            f"Size changed from {old_size} to {new_size}" if old_size and new_size and old_size != new_size else None,
            f"Area/box: {data.get('area_per_box')} m2" if data.get("area_per_box") is not None else None,
            f"Pieces/box: {data.get('pieces_per_box')}" if data.get("pieces_per_box") is not None else None,
        ])
    if action == "Product Deleted":
        return _join_sentences([
            f"Deleted {data.get('name')}" if data.get("name") else None,
            f"Product ID: {data.get('product_id')}" if data.get("product_id") else None,
        ])
    if action in {"Accessory Added", "Accessory Edited"}:
        return _join_sentences([
            _accessory_label(data),
            f"Category: {data.get('category')}" if data.get("category") else None,
            _money("Price", data.get("unit_price")),
        ])
    if action == "Accessory Deleted":
        return _join_sentences([
            f"Deleted {data.get('name')}" if data.get("name") else None,
            f"Accessory ID: {data.get('accessory_id')}" if data.get("accessory_id") else None,
        ])
    if action in {"User Created", "User Edited", "Password Changed"}:
        return _join_sentences([
            f"User: {data.get('username')}" if data.get("username") else None,
            f"Role: {data.get('role')}" if data.get("role") else None,
            f"Target user ID: {data.get('user_id')}" if data.get("user_id") else None,
        ])
    if action == "Rate Card Updated":
        return _join_sentences([
            f"{data.get('tile_size')} | {data.get('grade')}",
            _rate_change(data),
            _impact(data),
            f"Reason: {data.get('reason')}" if data.get("reason") else None,
        ])
    if action == "Tile Size Added":
        rates = data.get("rates") or {}
        return _join_sentences([
            f"Added size {data.get('tile_size')}",
            f"{data.get('pieces_per_box')} pieces/box | {data.get('area_per_box')} m2/box",
            "Rates: " + ", ".join(f"{grade} Rs. {rate}" for grade, rate in rates.items()) if rates else None,
            f"Reason: {data.get('reason')}" if data.get("reason") else None,
        ])
    if action in {"Product Rate Override Added", "Product Rate Override Updated"}:
        return _join_sentences([
            f"{data.get('product_name')} - {data.get('tile_size')} | {data.get('grade')}",
            _rate_change(data),
            f"Reason: {data.get('reason')}" if data.get("reason") else None,
        ])
    if action == "Product Rate Override Removed":
        return _join_sentences([
            f"Removed override for {data.get('product_name')} - {data.get('tile_size')} | {data.get('grade')}",
            _money("Old override", data.get("old_rate"), "/m2"),
            f"Reason: {data.get('reason')}" if data.get("reason") else None,
        ])

    return _generic(data)


def activity_reason(activity) -> str:
    data = _parse_details(getattr(activity, "action_details", None))
    if not data:
        return ""
    return str(data.get("reason") or data.get("notes") or "").strip()


def activity_dc_number(activity) -> str:
    data = _parse_details(getattr(activity, "action_details", None))
    if not data:
        return ""
    return str(data.get("dc_number") or "").strip()


def _parse_details(raw):
    if not raw:
        return {}
    if isinstance(raw, dict):
        return raw
    try:
        parsed = json.loads(raw)
        return parsed if isinstance(parsed, dict) else None
    except Exception:
        return None


def _format_tile_stock(data, include_reason):
    product = data.get("product_name") or _product_name(data.get("product_id"))
    size = data.get("tile_size") or _product_size(data.get("product_id"))
    head = f"{product} - {size}" if product and size else product or "Tile"
    parts = [head]
    if data.get("grade"):
        parts.append(str(data.get("grade")))
    parts.append(_quantity(data))
    lines = [" | ".join(part for part in parts if part)]
    dc_line = _dc_line(data.get("dc_number"))
    if dc_line:
        lines.append(dc_line)
    reason = data.get("reason") or data.get("notes")
    if include_reason and reason:
        lines.append(f"Reason: {reason}")
    return "\n".join(lines)


def _format_accessory_stock(data, include_reason):
    label = data.get("accessory_name") or _accessory_name(data.get("accessory_id")) or "Accessory"
    quantity = data.get("quantity")
    lines = [f"{label} | {quantity} units" if quantity is not None else label]
    dc_line = _dc_line(data.get("dc_number"))
    if dc_line:
        lines.append(dc_line)
    reason = data.get("reason") or data.get("notes")
    if include_reason and reason:
        lines.append(f"Reason: {reason}")
    return "\n".join(lines)


def _quantity(data):
    boxes = int(data.get("boxes") or 0)
    loose = int(data.get("loose_pieces") or 0)
    quantity = data.get("quantity")
    if boxes or loose:
        return f"{boxes} boxes + {loose} loose"
    if quantity is not None:
        return f"{quantity} units"
    return ""


def _dc_line(dc_number):
    if not dc_number:
        return None
    value = str(dc_number).strip()
    if not value:
        return None
    lower = value.lower()
    if lower.startswith("dc"):
        return value
    return f"DC# {value}"


def _product_name(product_id):
    product = _product(product_id)
    return getattr(product, "name", None) if product else None


def _product_size(product_id):
    product = _product(product_id)
    return getattr(product, "tile_size", None) if product else None


def _product(product_id):
    if not product_id:
        return None
    try:
        from repositories.product_repository import ProductRepository
        return ProductRepository.get_by_id(int(product_id))
    except Exception:
        return None


def _accessory_name(accessory_id):
    if not accessory_id:
        return None
    try:
        from repositories.accessory_repository import AccessoryRepository
        from utils.accessory_labels import accessory_display_label
        accessory = AccessoryRepository.get_by_id(int(accessory_id))
        return accessory_display_label(accessory) if accessory else None
    except Exception:
        return None


def _accessory_label(data):
    return " - ".join(str(part) for part in [
        data.get("company"),
        data.get("product_name"),
        data.get("colour"),
        data.get("size"),
    ] if part) or data.get("name")


def _money(label, value, suffix=""):
    if value is None:
        return None
    try:
        return f"{label}: {format_currency(value)}{suffix}"
    except Exception:
        return f"{label}: {value}{suffix}"


def _rate_change(data):
    old_rate = data.get("old_rate")
    new_rate = data.get("new_rate")
    if old_rate is None:
        return _money("New rate", new_rate, "/m2")
    return f"Rate: {format_currency(old_rate)}/m2 -> {format_currency(new_rate)}/m2"


def _impact(data):
    products = data.get("affected_products")
    branches = data.get("affected_branches")
    if products is None or branches is None:
        return None
    return f"Affects {products} products across {branches} branches"


def _join_sentences(parts):
    return "\n".join(str(part) for part in parts if part) or ""


def _generic(data):
    skipped = {"rate_per_sqm", "rate_per_box", "rate_per_piece", "rate_fields_ignored"}
    return "\n".join(
        f"{key.replace('_', ' ').title()}: {value}"
        for key, value in data.items()
        if key not in skipped and value not in (None, "")
    )
