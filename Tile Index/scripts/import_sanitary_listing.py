"""Preview the historical sanitary listing workbook. Stock changes go through the API."""

import argparse
import json
import re
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from openpyxl import load_workbook


SHEETS = {
    "Tile Index": ("Tile Index - Korangi", "Column1"),
    "Tile Cera": ("Tile Cera - Korangi", "Stock2"),
    "DHA": ("DHA", "Stock"),
}


def clean(value):
    return "" if value is None else str(value).strip()


def normalize(value):
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9]+", " ", clean(value).lower())).strip()


def decimal_value(value, field, sheet, row_number):
    if value is None or clean(value) == "":
        if field == "stock":
            return Decimal(0)
        raise ValueError(f"{sheet} row {row_number}: blank {field}")
    if isinstance(value, (int, float, Decimal)):
        return Decimal(str(value))
    text = clean(value).replace("Rs.", "").replace("Rs", "").replace(",", "").strip()
    try:
        return Decimal(text)
    except Exception as exc:
        raise ValueError(f"{sheet} row {row_number}: invalid {field} {value!r}") from exc


def parse_workbook(path):
    workbook = load_workbook(path, read_only=True, data_only=True)
    products = {}
    inventory = defaultdict(list)
    raw_rows = 0
    for sheet_name, (_branch_name, stock_column) in SHEETS.items():
        sheet = workbook[sheet_name]
        headers = [clean(cell.value) for cell in next(sheet.iter_rows(min_row=1, max_row=1))]
        columns = {header: index for index, header in enumerate(headers)}
        required = {"Company", "Product Name/Code", "Color", "Price", stock_column}
        missing_headers = required - columns.keys()
        if missing_headers:
            raise ValueError(f"{sheet_name}: missing columns {sorted(missing_headers)}")
        for row_number, values in enumerate(sheet.iter_rows(min_row=2, values_only=True), 2):
            company = clean(values[columns["Company"]])
            product_name = clean(values[columns["Product Name/Code"]])
            color = clean(values[columns["Color"]])
            if not any((company, product_name, color)):
                continue
            if not all((company, product_name, color)):
                raise ValueError(f"{sheet_name} row {row_number}: missing required identity field")
            raw_rows += 1
            key = (normalize(company), normalize(product_name), normalize(color))
            price = decimal_value(values[columns["Price"]], "price", sheet_name, row_number)
            stock = decimal_value(values[columns[stock_column]], "stock", sheet_name, row_number)
            if stock != stock.to_integral_value() or stock < 0:
                raise ValueError(f"{sheet_name} row {row_number}: stock must be a nonnegative integer")
            if key not in products:
                products[key] = {
                    "company_name": company,
                    "product_category": product_name,
                    "color": color,
                    "sale_price": price,
                }
            else:
                products[key]["sale_price"] = max(products[key]["sale_price"], price)
            inventory[(key, sheet_name)].append(int(stock))

    resolved_inventory = {
        key: max(values) for key, values in inventory.items()
    }
    if raw_rows != 370 or len(products) != 211 or len(resolved_inventory) != 362:
        raise ValueError(
            f"Workbook shape changed: rows={raw_rows}, products={len(products)}, inventory={len(resolved_inventory)}"
        )
    return products, resolved_inventory


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path)
    parser.add_argument("--commit", action="store_true", help=argparse.SUPPRESS)
    args = parser.parse_args()
    if args.commit:
        parser.error("The one-time replacement import is retired. Use sanitary Stock In/Out with the workbook reference.")

    products, inventory = parse_workbook(args.workbook)
    print(json.dumps({
        "mode": "workbook preview",
        "products": len(products),
        "inventory_rows": len(inventory),
        "zero_inventory": sum(quantity == 0 for quantity in inventory.values()),
        "nonzero_inventory": sum(quantity > 0 for quantity in inventory.values()),
    }, indent=2))


if __name__ == "__main__":
    main()
