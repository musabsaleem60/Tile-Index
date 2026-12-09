"""One-time Loose Pcs catalogue import. Dry run unless --commit is supplied.

Existing inventory is never overwritten: rerunning after sales must not reset stock.
"""

import argparse
import gzip
import json
import os
import sys
from datetime import datetime, timezone
from decimal import Decimal
from pathlib import Path

from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session


sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "backend"))
from app.models.entities import Branch, LoosePcsInventory, LoosePcsProduct, StockTransaction, User  # noqa: E402


CATALOGUE = """Kitchen Motif|12x24|1200
Kitchen Motif|12x12|1000
Kitchen Motif|8x12|700
Kitchen Motif|10x24|1100
Kitchen Motif|10x20|1000
Mashallah Glass|12x24|2000
Mashallah Sticker|12x24|1200
Mashallah Sticker|8x12|700
Silver Border|2x24|220
Silver Border Zigzag|2x24|220
Gold White Border Chain|2x24|220
Gold White Border|2x24|220
Golden Border Bunty|2x24|220
Golden Border Flower|2x24|220
Golden Border New|2x24|220
Golden Silver Border|2x24|220
Golden Border Butterfly|2x24|220
Golden Border|2x24|220
Silver Border Bunty|2x24|220
Silver Patti Flower|2x24|220
Silver Grey|1x24|170
Bunty Border Golden|1x24|170
Silver Patti Flower|1x24|170
Golden Border Bunty|1x24|170
Silver Border Bunty|1x24|170
Golden Border|0.5x24|120
Ayat Tiles|12x24|1200
Ayat Tiles|8x12|700
Ayat Tiles|12x12|1000"""

STOCK = """Kitchen Motif|12x24|Tile Cera - Korangi|4
Kitchen Motif|12x24|Tile Index - Korangi|45
Kitchen Motif|12x12|Tile Index - Korangi|3
Kitchen Motif|8x12|Tile Index - Korangi|3
Kitchen Motif|10x24|Tile Index - Korangi|9
Kitchen Motif|10x20|Tile Index - Korangi|3
Mashallah Glass|12x24|Tile Cera - Korangi|5
Mashallah Glass|12x24|Tile Index - Korangi|7
Mashallah Sticker|12x24|Tile Cera - Korangi|2
Mashallah Sticker|12x24|Tile Index - Korangi|11
Mashallah Sticker|8x12|Tile Index - Korangi|2
Silver Border|2x24|Tile Cera - Korangi|130
Silver Border Zigzag|2x24|Tile Cera - Korangi|20
Gold White Border Chain|2x24|Tile Cera - Korangi|135
Gold White Border|2x24|Tile Cera - Korangi|79
Golden Border Bunty|2x24|Tile Cera - Korangi|225
Golden Border Bunty|2x24|Tile Index - Korangi|138
Golden Border Flower|2x24|Tile Cera - Korangi|161
Golden Border New|2x24|Tile Cera - Korangi|90
Golden Border New|2x24|Tile Index - Korangi|79
Golden Silver Border|2x24|Tile Cera - Korangi|90
Golden Border Butterfly|2x24|Tile Cera - Korangi|90
Golden Border|2x24|Tile Cera - Korangi|23
Silver Border Bunty|2x24|Tile Index - Korangi|273
Silver Patti Flower|2x24|Tile Index - Korangi|190
Silver Grey|1x24|Tile Cera - Korangi|124
Bunty Border Golden|1x24|Tile Cera - Korangi|85
Silver Patti Flower|1x24|Tile Index - Korangi|168
Golden Border Bunty|1x24|Tile Index - Korangi|224
Silver Border Bunty|1x24|Tile Index - Korangi|80
Golden Border|0.5x24|Tile Cera - Korangi|100
Ayat Tiles|12x24|Tile Index - Korangi|6
Ayat Tiles|8x12|Tile Index - Korangi|25
Ayat Tiles|12x12|Tile Index - Korangi|2"""


def _parse():
    catalogue = {}
    for line in CATALOGUE.splitlines():
        name, size, price = line.split("|")
        key = (name, size)
        if key in catalogue:
            raise ValueError(f"Duplicate catalogue identity: {key}")
        catalogue[key] = Decimal(price)
    stock = {}
    for line in STOCK.splitlines():
        name, size, branch, quantity = line.split("|")
        key = (name, size, branch)
        if key in stock or (name, size) not in catalogue:
            raise ValueError(f"Duplicate or unknown stock identity: {key}")
        stock[key] = int(quantity)
    assert len(catalogue) == 29 and len(stock) == 34
    return catalogue, stock


def plan(session):
    catalogue, stock = _parse()
    branches = {branch.name: branch for branch in session.scalars(select(Branch)).all()}
    missing = {key[2] for key in stock} - branches.keys()
    if missing:
        raise ValueError(f"Missing branches: {sorted(missing)}")
    existing_products = {(p.name, p.size): p for p in session.scalars(select(LoosePcsProduct)).all()}
    existing_stock = {(row.product_id, row.branch_id): row for row in session.scalars(select(LoosePcsInventory)).all()}
    products_to_create, stock_to_create, conflicts = [], [], []
    for key, price in catalogue.items():
        existing = existing_products.get(key)
        if existing is None:
            products_to_create.append((key, price))
        elif Decimal(str(existing.price)) != price:
            conflicts.append(f"Price conflict {key}: existing {existing.price}, sheet {price}")
    for (name, size, branch), quantity in stock.items():
        product = existing_products.get((name, size))
        row = existing_stock.get((product.id, branches[branch].id)) if product else None
        if row is None:
            stock_to_create.append(((name, size, branch), quantity))
        elif row.quantity != quantity:
            conflicts.append(f"Stock differs {name} / {size} / {branch}: existing {row.quantity}, import {quantity}; will not overwrite")
    return products_to_create, stock_to_create, conflicts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--commit", action="store_true", help="Write after dry-run review and backup")
    parser.add_argument("--backup", type=Path, help="Fresh compressed full-row snapshot, required for --commit")
    parser.add_argument("--actor", help="Username to attribute recorded stock movements to")
    args = parser.parse_args()
    url = os.environ.get("DATABASE_URL")
    if not url:
        raise SystemExit("DATABASE_URL is required")
    if args.commit:
        if not args.actor:
            raise SystemExit("--commit requires --actor")
        if not args.backup or not args.backup.is_file() or args.backup.stat().st_size < 100:
            raise SystemExit("--commit requires a nonempty --backup JSON.gz snapshot")
        with gzip.open(args.backup, "rt", encoding="utf-8") as handle:
            backup = json.load(handle)
        if backup.get("format") != "tile-index-full-row-snapshot-v1":
            raise SystemExit("Backup format is not a full-row snapshot")
        created = datetime.fromisoformat(backup["created_at"])
        if created.tzinfo is None or not 0 <= (datetime.now(timezone.utc) - created).total_seconds() <= 14400:
            raise SystemExit("Backup must be fresh (created within four hours)")
    engine = create_engine(url)
    with Session(engine) as session:
        products, stock, conflicts = plan(session)
        print(f"Products to create: {len(products)}")
        for (name, size), price in products:
            print(f"  PRODUCT {name} | {size} | Rs. {price}")
        print(f"Inventory rows to create: {len(stock)}")
        for (name, size, branch), quantity in stock:
            print(f"  STOCK {name} | {size} | {branch} | {quantity} pieces")
        print(f"Conflicts: {len(conflicts)}")
        for conflict in conflicts:
            print(f"  {conflict}")
        if not args.commit:
            print("DRY RUN ONLY - no writes")
            return
        if conflicts:
            raise SystemExit("Aborted: resolve conflicts first")
        actor = session.scalar(select(User).where(User.username == args.actor, User.is_active.is_(True)))
        if actor is None:
            raise SystemExit("--actor must be an active user")
        branches = {branch.name: branch.id for branch in session.scalars(select(Branch)).all()}
        existing = {(p.name, p.size): p for p in session.scalars(select(LoosePcsProduct)).all()}
        with session.begin_nested():
            for (name, size), price in products:
                product = LoosePcsProduct(name=name, size=size, price=price, sku=f"PENDING-{name}-{size}")
                session.add(product)
                session.flush()
                product.sku = f"LPC-{product.id:06d}"
                existing[(name, size)] = product
            for (name, size, branch), quantity in stock:
                product_id = existing[(name, size)].id
                branch_id = branches[branch]
                session.add(LoosePcsInventory(product_id=product_id, branch_id=branch_id, quantity=quantity))
                if quantity:
                    session.add(StockTransaction(
                        user_id=actor.id, branch_id=branch_id, loose_pcs_product_id=product_id,
                        item_type="loose_pcs", transaction_type="IN", quantity=quantity,
                        notes="Loose Pcs opening catalogue import",
                    ))
        session.commit()
        print(f"Committed {len(products)} products and {len(stock)} inventory rows")


if __name__ == "__main__":
    main()
