from datetime import date, datetime, time, timedelta, timezone
from io import BytesIO
from typing import Literal
from zoneinfo import ZoneInfo

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import Response
from openpyxl import Workbook
from openpyxl.cell import WriteOnlyCell
from sqlalchemy.orm import Session

from app.api.deps import ensure_branch_access, get_current_user
from app.core.currency import format_currency
from app.db.session import get_db
from app.models.entities import User
from app.services import stock_ledger as ledger


router = APIRouter(prefix="/stock-ledger", tags=["stock ledger"])
Category = Literal["tile", "accessory", "loose_pcs", "sanitary", "master_sanitary"]
Movement = Literal["Stock In", "Stock Out", "Sale", "Void", "Return", "Exchange In", "Exchange Out", "Opening"]
BUSINESS_TZ = ZoneInfo("Asia/Karachi")


def _start_of_day(day):
    return datetime.combine(day, time.min, BUSINESS_TZ).astimezone(timezone.utc)


def _filters(
    category: Category,
    user: User = Depends(get_current_user),
    product_id: int | None = Query(None, gt=0),
    branch_id: int | None = Query(None, gt=0),
    grade: str | None = Query(None, max_length=80),
    search: str | None = Query(None, max_length=160),
    date_from: date | None = None,
    date_to: date | None = None,
    movement: Movement | None = None,
):
    if branch_id is not None:
        ensure_branch_access(user, branch_id)
    elif user.role != "admin" and not (user.role == "employee" and user.branch_id is None):
        if user.branch_id is None:
            raise HTTPException(403, "Branch access denied")
        branch_id = user.branch_id
    if date_from and date_to and date_from > date_to:
        raise HTTPException(422, "From date must be on or before To date")
    if date_to == date.max:
        raise HTTPException(422, "To date is out of range")
    if grade and category != "tile":
        raise HTTPException(422, "Grade is available for Tiles")
    return ledger.parameters(
        category=category, product_id=product_id, branch_id=branch_id, grade=grade, search=search,
        date_from=_start_of_day(date_from) if date_from else None,
        date_to=_start_of_day(date_to + timedelta(days=1)) if date_to else None,
        movement=movement,
    )


def _date_time(value):
    if isinstance(value, str):
        value = datetime.fromisoformat(value)
    if value is not None and value.tzinfo is None:
        return value.replace(tzinfo=timezone.utc)
    return value


def _entry(row):
    result = dict(row)
    for key in ("occurred_at", "snapshot_at"):
        result[key] = _date_time(result[key])
    return result


@router.get("/products")
def products(
    params: dict = Depends(_filters),
    db: Session = Depends(get_db),
):
    rows = ledger.query(
        db, "WITH " + ledger.CATALOG + " SELECT * FROM catalog ORDER BY LOWER(product), product_id", params,
    ).mappings()
    return [dict(row) for row in rows]


@router.get("/summary")
def summary(params: dict = Depends(_filters), db: Session = Depends(get_db)):
    if params["product_id"] is None:
        raise HTTPException(422, "Select a product to view its stock summary")
    product = ledger.query(db, "WITH " + ledger.CATALOG + " SELECT * FROM catalog", params).mappings().first()
    if product is None:
        raise HTTPException(404, "Product not found")

    details = [dict(row) for row in ledger.query(db, "WITH " + ledger.SUMMARY, params).mappings()]
    totals = {key: sum(row[key] for row in details) for key in (
        "opening_qty", "qty_in", "qty_out", "live_qty", "ledger_qty", "difference",
    )}
    return {
        **dict(product),
        **totals,
        "closing_qty": totals["opening_qty"] + totals["qty_in"] - totals["qty_out"],
        "mismatch": any(row["difference"] for row in details),
        "details": details,
    }


def _export_workbook(rows, all_branches):
    book = Workbook(write_only=True)
    sheet = book.create_sheet("Stock Ledger")
    sheet.freeze_panes = "A2"
    sheet.append((
        "Date and time (PKT)", "Category", "Product", "Grade", "Branch", "Movement",
        "Reference", "Qty In", "Qty Out", "Grade Balance", "Branch Balance", "All Branches Balance",
        "User", "Unit Price", "Rate per Box", "Rate per Piece", "Line Total", "Opening Snapshot (PKT)",
    ))
    for raw in rows:
        row = _entry(raw)
        category, pack = row["category"], row["pack"]

        def qty(key):
            return ledger.display_quantity(row[key], category, pack) if category == "tile" else row[key]

        def price(key):
            return format_currency(row[key]) if row[key] is not None else None

        snapshot = row["snapshot_at"]
        values = (
            row["occurred_at"].astimezone(BUSINESS_TZ).replace(tzinfo=None),
            ledger.CATEGORIES[category], row["product"], row["grade"], row["branch"], row["movement"],
            row["reference"], qty("qty_in"), qty("qty_out"), qty("grade_balance") if category == "tile" else None,
            qty("branch_balance"), qty("total_balance") if all_branches else None, row["username"],
            price("unit_price"), price("rate_per_box"), price("rate_per_piece"), price("line_total"),
            snapshot.astimezone(BUSINESS_TZ).replace(tzinfo=None) if snapshot else None,
        )
        cells = []
        for value in values:
            cell = WriteOnlyCell(sheet, value=value)
            if isinstance(value, str):
                cell.data_type = "s"
            elif isinstance(value, datetime):
                cell.number_format = "yyyy-mm-dd hh:mm:ss"
            cells.append(cell)
        sheet.append(cells)
    result = BytesIO()
    book.save(result)
    return result.getvalue()


@router.get("/export")
def export(
    params: dict = Depends(_filters),
    newest: bool = True,
    db: Session = Depends(get_db),
):
    rows = ledger.entries(db, params, newest=newest)
    return Response(
        _export_workbook(rows, params["branch_id"] is None),
        media_type="application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
        headers={"Content-Disposition": 'attachment; filename="stock-ledger.xlsx"'},
    )


@router.get("")
def list_entries(
    params: dict = Depends(_filters),
    newest: bool = True,
    limit: int = Query(100, ge=1, le=500),
    offset: int = Query(0, ge=0),
    db: Session = Depends(get_db),
):
    results = list(ledger.entries(db, params, newest=newest, limit=limit + 1, offset=offset))
    return {"entries": [_entry(row) for row in results[:limit]], "has_more": len(results) > limit}
