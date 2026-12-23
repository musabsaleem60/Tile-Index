from datetime import datetime, timedelta, timezone
from io import BytesIO
import json
import os
from types import SimpleNamespace

import pytest
from fastapi import HTTPException
from openpyxl import load_workbook
from sqlalchemy import create_engine, select

os.environ.setdefault("DATABASE_URL", "sqlite:///:memory:")
os.environ.setdefault("SECRET_KEY", "stock-ledger-test")

from sqlalchemy.orm import Session
from app.api import catalog, inventory, loose_pcs, master_sanitary, rates, stock, stock_ledger as api
from app.models.base import Base
from app.models.entities import (
    Accessory, AccessoryInventory, ActivityLog, Branch, Inventory, Invoice, LoosePcsProduct,
    MasterSanitaryInventory, MasterSanitaryProduct, Product, ProductClientCode, ProductRateOverride, ReturnExchangeItem,
    SanitaryInventory, SanitaryProduct, StockLedgerOpening, StockTransaction, TileRate, TileSize, User,
)
from app.schemas.common import InvoiceCreate, InvoiceReturnCreate, ProductIn, SimpleQuantityRequest, StockInRequest
from app.services import invoices, returns, stock_ledger as ledger
from app.services.tile_pricing import canonical_tile_size, resolve_tile_price
from scripts.build_ledger_openings import snapshot


T0 = datetime(2026, 10, 27, 4, tzinfo=timezone.utc)
GRADE = "G1 Prime"
FIELDS = dict(tile="product_id", accessory="accessory_id", loose_pcs="loose_pcs_product_id",
              sanitary="sanitary_product_id", master_sanitary="master_sanitary_product_id")


@pytest.fixture
def engine():
    engine = create_engine("sqlite:///:memory:")
    Base.metadata.create_all(engine)
    seed_database(engine)
    yield engine
    engine.dispose()


def seed_database(engine):
    with Session(engine) as db:
        db.add_all([
            Branch(id=1, name="Selling", code="SELL"), Branch(id=2, name="Source", code="SRC"),
            User(id=1, username="operator", password_hash="unused", role="admin"),
            Product(id=1, name="Ivory tile", item_code="T-1", tile_size="12x24", pieces_per_box=5, area_per_box=1.5),
            TileSize(tile_size="12x24", pieces_per_box=5, area_per_box=1.5),
            Accessory(id=1, name="White spacer", colour="White", category="Spacers", unit_price=50),
            LoosePcsProduct(id=1, name="Loose bar", size="2x24", sku="LP-1", price=50),
            SanitaryProduct(id=1, company_name="Local", product_category="Basin", color="White", sku="SAN-1", sale_price=50),
            MasterSanitaryProduct(id=1, name="Mixer", color="Chrome", normalized_name="mixer",
                                  normalized_color="chrome", sku="MS-1"),
        ])
        db.flush()
        db.add_all([
            ProductClientCode(product_id=1, client_code="SPECIAL_10"),
            TileRate(tile_size="12x24", grade=GRADE, rate_per_meter=100),
            MasterSanitaryInventory(product_id=1, branch_id=1, quantity=0, price=50),
            MasterSanitaryInventory(product_id=1, branch_id=2, quantity=0, price=50),
        ])
        db.commit()


def adjust(db, category, direction, branch, qty, *, grade=GRADE):
    user = db.get(User, 1)
    common = {"branch_id": branch, "notes": "Warehouse correction", "dc_number": "DC-123"}
    if category == "tile":
        method = inventory.tile_stock_in if direction == "in" else inventory.tile_stock_out
        boxes, pieces = divmod(qty, 5)
        method(StockInRequest(
            **common, product_id=1, grade=grade, boxes=boxes, loose_pieces=pieces,
            rate_per_sqm=100, rate_per_box=150, rate_per_piece=30,
        ), db, user)
        return
    module, prefix = {
        "accessory": (inventory, "accessory_"), "sanitary": (inventory, "sanitary_"),
        "loose_pcs": (loose_pcs, ""), "master_sanitary": (master_sanitary, ""),
    }[category]
    method = getattr(module, f"{prefix}stock_{direction}")
    method(1, SimpleQuantityRequest(**common, quantity=qty), db, user)


def item(category, qty, branch):
    return {
        "item_type": category, FIELDS[category]: 1, "source_branch_id": branch,
        **({"grade": GRADE, "boxes": qty // 5, "loose_pieces": qty % 5} if category == "tile" else {"quantity": qty}),
    }


def sell(db, category, qty, source, date):
    invoice = invoices.create_invoice(db, InvoiceCreate(
        branch_id=1, customer_name="Test customer", items=[item(category, qty, source)],
    ), db.get(User, 1))
    invoice.invoice_date = date
    db.commit()
    return invoice


def receive_return(db, category, invoice, qty, date, exchange_qty=0):
    requested = item(category, qty, 2)
    returns.create_return(db, invoice.id, InvoiceReturnCreate(
        return_date=date, reason="Customer requested reversal",
        return_items=[dict(requested, invoice_item_id=invoice.items[0].id)],
        exchange_items=[item(category, exchange_qty, 2)] if exchange_qty else [],
    ), db.get(User, 1))
    db.commit()


def test_product_size_is_canonical_on_create_and_edit_with_audit(engine):
    with Session(engine) as db:
        user = db.get(User, 1)
        values = dict(name="New tile", area_per_box=1.5, pieces_per_box=5)
        product = catalog.create_product(ProductIn(**values, tile_size=" 12 X 24 "), db, user)
        assert product.tile_size == "12x24"

        product.tile_size = "12X24"  # Existing catalogue entry from before size normalization.
        db.commit()
        edited = catalog.update_product(product.id, ProductIn(**values, tile_size="12 x24"), db, user)
        assert (edited.tile_size, edited.pieces_per_box, edited.area_per_box) == ("12x24", 5, 1.5)
        audit = db.scalar(select(ActivityLog).where(ActivityLog.action_type == "Product Edited"))
        details = json.loads(audit.action_details)
        assert (details["old_tile_size"], details["new_tile_size"]) == ("12X24", "12x24")
        status = rates.size_status("12 X 24", db, user)
        assert status["tile_size"] == "12x24"
        assert status["missing_grades"] == ["G2 Standard", "G3 Regular"]


def test_numeric_size_normalization_preserves_distinct_or_ambiguous_labels():
    labels = ["24x24", "24x24 HPP", "12x24", "12X24"]
    assert canonical_tile_size("24 X 24", labels) == "24x24"
    assert canonical_tile_size("24x24 HPP", labels) == "24x24 HPP"
    assert canonical_tile_size("12 x 24", labels) == "12 x 24"
    assert canonical_tile_size("12X24", labels) == "12X24"
    assert canonical_tile_size("24 x 12", labels) == "24 x 12"


def test_legacy_numeric_size_rate_works_on_sale_and_exchange(engine):
    with Session(engine) as db:
        product = db.get(Product, 1)
        product.tile_size = "12 X 24"
        db.commit()
        adjust(db, "tile", "in", 2, 30)
        date = datetime.now(timezone.utc)
        invoice = sell(db, "tile", 8, 2, date)
        assert (invoice.items[0].rate_per_box, invoice.items[0].rate_per_piece) == (150, 30)
        receive_return(db, "tile", invoice, 2, date + timedelta(seconds=1), exchange_qty=3)
        replacement = db.scalar(select(ReturnExchangeItem))
        assert (replacement.rate_per_box, replacement.rate_per_piece) == (150, 30)

        product.tile_size = "12x24 HPP"
        db.flush()
        assert resolve_tile_price(db, product, GRADE) is None


def test_overview_keeps_stocked_grades_with_missing_rates(engine):
    with Session(engine) as db:
        db.get(Product, 1).tile_size = "12 X 24"
        db.add_all([
            Inventory(product_id=1, branch_id=1, grade="G3 Regular", boxes=2, loose_pieces=1),
            Inventory(product_id=1, branch_id=1, grade=GRADE, boxes=1, loose_pieces=0),
            ProductRateOverride(product_id=1, grade=GRADE, rate_per_meter=120),
        ])
        db.commit()
        user = db.get(User, 1)
        rows = stock.stock_overview(item_type="tiles", branch_id=1, db=db, _=user)["tiles"]
        by_grade = {row["grade"]: row for row in rows}
        assert (by_grade[GRADE]["rate_per_box"], by_grade[GRADE]["rate_source"]) == (180, "override")
        regular = by_grade["G3 Regular"]
        assert regular["total_pieces"] == 11
        assert regular["rate_missing"] is True
        assert regular["rate_per_piece"] is None


@pytest.mark.parametrize("category", list(FIELDS))
def test_each_stock_movement_and_running_balance(engine, category):
    with Session(engine) as db:
        adjust(db, category, "in", 1, 30)
        adjust(db, category, "in", 2, 60)
        adjust(db, category, "out", 2, 3)
        # Assign document times after the ordinary receipts regardless of the test host's clock.
        date = datetime.now(timezone.utc) + timedelta(seconds=2)
        own = sell(db, category, 2, 1, date)
        cross = sell(db, category, 8, 2, date + timedelta(seconds=1))
        receive_return(db, category, cross, 2, date + timedelta(seconds=2))
        receive_return(db, category, cross, 1, date + timedelta(seconds=3), exchange_qty=3)
        voided = sell(db, category, 4, 2, date + timedelta(seconds=4))
        invoices.void_invoice(db, voided.id, "Correct a mistaken invoice", db.get(User, 1))
        voided.voided_at = date + timedelta(seconds=5)
        db.commit()

        params = ledger.parameters(category=category, product_id=1)
        rows = list(ledger.entries(db, params, newest=False))
        assert len(rows) == 10
        assert all(row["username"] == "operator" for row in rows)
        branch1 = [row for row in rows if row["branch_id"] == 1]
        assert [(row["movement"], row["delta"], row["branch_balance"]) for row in branch1] == [
            ("Stock In", 30, 30), ("Sale", -2, 28),
        ]
        assert branch1[-1]["reference"] == own.invoice_number
        branch2 = [row for row in rows if row["branch_id"] == 2]
        assert [(r["movement"], r["qty_in"], r["qty_out"], r["branch_balance"]) for r in branch2] == [
            ("Stock In", 60, 0, 60), ("Stock Out", 0, 3, 57), ("Sale", 0, 8, 49), ("Return", 2, 0, 51),
            ("Exchange Out", 0, 3, 48), ("Exchange In", 1, 0, 49), ("Sale", 0, 4, 45), ("Void", 4, 0, 49),
        ]
        assert branch2[0]["reference"] == "DC-123 / Warehouse correction"
        assert all(row["grade"] == (GRADE if category == "tile" else "") for row in rows)
        assert branch2[2]["reference"] == cross.invoice_number
        assert branch2[2]["line_total"] == (240 if category == "tile" else 400)
        assert rows[-1]["total_balance"] == 77
        assert api.summary(params, db)["live_qty"] == 77
        assert api.summary(params, db)["mismatch"] is False
        only_sale = ledger.parameters(category=category, product_id=1, branch_id=2, movement="Sale")
        only_sale_rows = list(ledger.entries(db, only_sale, newest=False))
        assert [r["branch_balance"] for r in only_sale_rows] == [49, 45]
        assert len(list(ledger.entries(db, only_sale, newest=False, limit=1, offset=1))) == 1

        workbook = load_workbook(BytesIO(api.export(only_sale, False, db).body), data_only=False)
        exported = list(workbook.active.values)
        assert len(exported) == 3
        assert exported[1][4:7] == ("Source", "Sale", cross.invoice_number)
        assert exported[1][14 if category == "tile" else 13] == ("Rs. 150.00" if category == "tile" else "Rs. 50.00")


def test_openings_keep_grade_gaps_and_do_not_absorb_later_changes(engine):
    with Session(engine) as db:
        db.add_all([
            Inventory(product_id=1, branch_id=1, grade=GRADE, boxes=2, loose_pieces=1),
            Inventory(product_id=1, branch_id=1, grade="G2 Standard", boxes=1, loose_pieces=0),
        ])
        db.commit()
        adjust(db, "tile", "in", 1, 7)
    with engine.begin() as connection:
        _, preview = snapshot(connection)
        assert {r["grade"]: r["opening_qty"] for r in preview if r["category"] == "tile"} == {
            GRADE: 11, "G2 Standard": 5,
        }
        assert connection.execute(select(StockLedgerOpening)).first() is None
    with engine.begin() as connection:
        snapshot(connection, apply=True)
    with pytest.raises(ValueError, match="already exist"):
        with engine.begin() as connection:
            snapshot(connection, apply=True)

    with Session(engine) as db:
        params = ledger.parameters(category="tile", product_id=1, branch_id=1)
        rows = list(ledger.entries(db, params, newest=False))
        assert [(r["movement"], r["grade"], r["grade_balance"], r["branch_balance"]) for r in rows] == [
            ("Opening", GRADE, 11, 11), ("Opening", "G2 Standard", 5, 16), ("Stock In", GRADE, 18, 23),
        ]
        assert not api.summary(params, db)["mismatch"]
        adjust(db, "tile", "in", 1, 2)
        assert not api.summary(params, db)["mismatch"]

        rows = {row.grade: row for row in db.scalars(select(Inventory)).all()}
        rows[GRADE].loose_pieces += 1
        rows["G2 Standard"].boxes = 0
        rows["G2 Standard"].loose_pieces = 4
        db.commit()
        totals = api.summary(params, db)
        assert totals["difference"] == 0
        assert totals["mismatch"]
        assert {row["difference"] for row in totals["details"]} == {-1, 1}
        assert totals["opening_qty"] == 16


def test_date_filter_and_search_leave_running_balance_intact(engine):
    with Session(engine) as db:
        db.add_all([
            StockTransaction(user_id=1, branch_id=1, product_id=1, grade=GRADE, boxes=1, transaction_type="IN",
                             transaction_date=T0 - timedelta(days=1), notes="=unsafe formula"),
            StockTransaction(user_id=1, branch_id=1, product_id=1, grade=GRADE, loose_pieces=2, transaction_type="OUT",
                             transaction_date=T0),
        ])
        db.commit()
        params = ledger.parameters(category="tile", product_id=1, date_from=T0, search="SPECIAL_10")
        rows = list(ledger.entries(db, params, newest=False))
        assert [(r["movement"], r["branch_balance"]) for r in rows] == [("Stock Out", 3)]
        summary = api.summary(params, db)
        assert (summary["opening_qty"], summary["qty_out"], summary["closing_qty"]) == (5, 2, 3)
        workbook = load_workbook(BytesIO(api.export(ledger.parameters(category="tile"), False, db).body))
        assert workbook.active["G2"].value == "=unsafe formula"
        assert workbook.active["G2"].data_type == "s"


def test_catalogue_cannot_silently_remove_or_reinterpret_stock(engine):
    with Session(engine) as db:
        user = db.get(User, 1)
        db.add_all([
            AccessoryInventory(accessory_id=1, branch_id=1, quantity=10),
            SanitaryInventory(sanitary_product_id=1, branch_id=2, quantity=5),
            Inventory(product_id=1, branch_id=1, grade=GRADE, boxes=1, loose_pieces=0),
        ])
        db.commit()
        for delete in (catalog.delete_accessory, catalog.delete_sanitary_product):
            with pytest.raises(HTTPException) as exc:
                delete(1, db, user)
            assert exc.value.status_code == 409
        data = ProductIn(name="Ivory tile", tile_size="12x24", pieces_per_box=6, area_per_box=1.5)
        with pytest.raises(HTTPException) as exc:
            catalog.update_product(1, data, db, user)
        assert exc.value.status_code == 409


def test_ledger_branch_filter_uses_same_access_as_stock():
    user = SimpleNamespace(role="employee", branch_id=2)
    filters = dict(category="tile", user=user, product_id=None, grade=None, search=None)
    assert api._filters(**filters, branch_id=None)["branch_id"] == 2
    with pytest.raises(HTTPException) as exc:
        api._filters(**filters, branch_id=1)
    assert exc.value.status_code == 403
