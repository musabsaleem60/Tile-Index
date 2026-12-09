from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import select
from sqlalchemy.orm import Session
from app.api.deps import ensure_branch_access, get_current_user
from app.db.session import get_db
from app.models.entities import (
    Accessory,
    AccessoryInventory,
    Inventory,
    Product,
    SanitaryInventory,
    SanitaryStockTransaction,
    StockTransaction,
    User,
)
from app.schemas.common import AccessoryInventoryOut, InventoryOut, SanitaryInventoryOut, SimpleQuantityRequest, StockInRequest
from app.services.audit import write_audit_log
from app.services.accessory_labels import accessory_display_label
from app.services.tile_pricing import resolve_tile_price
from stock_math import deduct_verbatim_stock, total_pieces


router = APIRouter(prefix="/inventory", tags=["inventory"])


def _require_stock_out_reason(notes: str | None) -> str:
    reason = (notes or "").strip()
    if len(reason) < 5:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Please enter a reason for removing stock.",
        )
    return reason


def _clean_dc_number(dc_number: str | None) -> str | None:
    value = (dc_number or "").strip()
    return value or None


@router.get("/tiles/{branch_id}", response_model=list[InventoryOut])
def list_tile_inventory(branch_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_branch_access(current_user, branch_id)
    rows = db.scalars(select(Inventory).where(Inventory.branch_id == branch_id).order_by(Inventory.product_id, Inventory.grade)).all()
    output = []
    for inventory in rows:
        price = resolve_tile_price(db, inventory.product, inventory.grade)
        output.append({
            "id": inventory.id,
            "branch_id": inventory.branch_id,
            "product_id": inventory.product_id,
            "grade": inventory.grade,
            "boxes": inventory.boxes,
            "loose_pieces": inventory.loose_pieces,
            "rate_per_sqm": price.rate_per_sqm if price else 0,
            "rate_per_box": price.rate_per_box if price else 0,
            "rate_per_piece": price.rate_per_piece if price else 0,
            "updated_at": inventory.updated_at,
        })
    return output


@router.post("/tiles/stock-in", response_model=InventoryOut)
def tile_stock_in(payload: StockInRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_branch_access(current_user, payload.branch_id)
    dc_number = _clean_dc_number(payload.dc_number)
    if payload.boxes == 0 and payload.loose_pieces == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Stock quantity is required")

    product = db.get(Product, payload.product_id, with_for_update={"read": True})
    if not product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")

    inventory = db.scalar(
        select(Inventory).where(
            Inventory.branch_id == payload.branch_id,
            Inventory.product_id == payload.product_id,
            Inventory.grade == payload.grade,
        ).with_for_update()
    )
    if not inventory:
        inventory = Inventory(
            branch_id=payload.branch_id,
            product_id=payload.product_id,
            grade=payload.grade,
            boxes=0,
            loose_pieces=0,
            rate_per_sqm=0,
            rate_per_box=0,
            rate_per_piece=0,
        )
        db.add(inventory)

    inventory.boxes += payload.boxes
    inventory.loose_pieces += payload.loose_pieces
    db.add(StockTransaction(
        user_id=current_user.id,
        branch_id=payload.branch_id,
        product_id=payload.product_id,
        grade=payload.grade,
        transaction_type="IN",
        boxes=payload.boxes,
        loose_pieces=payload.loose_pieces,
        notes=payload.notes,
        dc_number=dc_number,
    ))
    audit_payload = {
        "branch_id": payload.branch_id,
        "product_id": payload.product_id,
        "product_name": product.name,
        "tile_size": product.tile_size,
        "grade": payload.grade,
        "boxes": payload.boxes,
        "loose_pieces": payload.loose_pieces,
        "notes": payload.notes,
        "dc_number": dc_number,
    }
    write_audit_log(db, current_user, "Stock IN", audit_payload, payload.branch_id)
    db.commit()
    db.refresh(inventory)
    return inventory


@router.post("/tiles/stock-out", response_model=InventoryOut)
def tile_stock_out(payload: StockInRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_branch_access(current_user, payload.branch_id)
    reason = _require_stock_out_reason(payload.notes)
    dc_number = _clean_dc_number(payload.dc_number)
    if payload.boxes == 0 and payload.loose_pieces == 0:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Stock quantity is required")

    product = db.get(Product, payload.product_id, with_for_update={"read": True})
    if not product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")

    inventory = db.scalar(
        select(Inventory).where(
            Inventory.branch_id == payload.branch_id,
            Inventory.product_id == payload.product_id,
            Inventory.grade == payload.grade,
        ).with_for_update()
    )
    if not inventory:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="No stock found")

    available = total_pieces(inventory.boxes, inventory.loose_pieces, product.pieces_per_box)
    requested = total_pieces(payload.boxes, payload.loose_pieces, product.pieces_per_box)
    if requested > available:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Insufficient stock")

    try:
        inventory.boxes, inventory.loose_pieces = deduct_verbatim_stock(
            inventory.boxes,
            inventory.loose_pieces,
            payload.boxes,
            payload.loose_pieces,
            product.pieces_per_box,
        )
    except ValueError:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Insufficient stock")

    db.add(StockTransaction(
        user_id=current_user.id,
        branch_id=payload.branch_id,
        product_id=payload.product_id,
        grade=payload.grade,
        transaction_type="OUT",
        boxes=payload.boxes,
        loose_pieces=payload.loose_pieces,
        notes=reason,
        dc_number=dc_number,
    ))
    audit_payload = {
        "branch_id": payload.branch_id,
        "product_id": payload.product_id,
        "product_name": product.name,
        "tile_size": product.tile_size,
        "grade": payload.grade,
        "boxes": payload.boxes,
        "loose_pieces": payload.loose_pieces,
        "reason": reason,
        "dc_number": dc_number,
    }
    write_audit_log(db, current_user, "Stock OUT", audit_payload, payload.branch_id)
    db.commit()
    db.refresh(inventory)
    return inventory


@router.get("/accessories/{branch_id}", response_model=list[AccessoryInventoryOut])
def list_accessory_inventory(branch_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_branch_access(current_user, branch_id)
    return db.scalars(select(AccessoryInventory).where(AccessoryInventory.branch_id == branch_id)).all()


@router.post("/accessories/{accessory_id}/stock-in", response_model=AccessoryInventoryOut)
def accessory_stock_in(accessory_id: int, payload: SimpleQuantityRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_branch_access(current_user, payload.branch_id)
    dc_number = _clean_dc_number(payload.dc_number)
    accessory = db.get(Accessory, accessory_id)
    if not accessory:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Accessory not found")
    inventory = db.scalar(
        select(AccessoryInventory).where(
            AccessoryInventory.branch_id == payload.branch_id,
            AccessoryInventory.accessory_id == accessory_id,
        ).with_for_update()
    )
    if not inventory:
        inventory = AccessoryInventory(branch_id=payload.branch_id, accessory_id=accessory_id, quantity=0)
        db.add(inventory)
    inventory.quantity += payload.quantity
    db.add(StockTransaction(
        user_id=current_user.id,
        branch_id=payload.branch_id,
        accessory_id=accessory_id,
        item_type="accessory",
        transaction_type="IN",
        quantity=payload.quantity,
        notes=payload.notes,
        dc_number=dc_number,
    ))
    write_audit_log(
        db,
        current_user,
        "Accessory Stock IN",
        {
            "accessory_id": accessory_id,
            "accessory_name": accessory_display_label(accessory),
            "category": accessory.category,
            "branch_id": payload.branch_id,
            "quantity": payload.quantity,
            "notes": payload.notes,
            "dc_number": dc_number,
        },
        payload.branch_id,
    )
    db.commit()
    db.refresh(inventory)
    return inventory


@router.post("/accessories/{accessory_id}/stock-out", response_model=AccessoryInventoryOut)
def accessory_stock_out(accessory_id: int, payload: SimpleQuantityRequest, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_branch_access(current_user, payload.branch_id)
    reason = _require_stock_out_reason(payload.notes)
    dc_number = _clean_dc_number(payload.dc_number)
    accessory = db.get(Accessory, accessory_id)
    if not accessory:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Accessory not found")
    inventory = db.scalar(
        select(AccessoryInventory).where(
            AccessoryInventory.branch_id == payload.branch_id,
            AccessoryInventory.accessory_id == accessory_id,
        ).with_for_update()
    )
    if not inventory or inventory.quantity < payload.quantity:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Insufficient accessory stock")
    inventory.quantity -= payload.quantity
    db.add(StockTransaction(
        user_id=current_user.id,
        branch_id=payload.branch_id,
        accessory_id=accessory_id,
        item_type="accessory",
        transaction_type="OUT",
        quantity=payload.quantity,
        notes=reason,
        dc_number=dc_number,
    ))
    write_audit_log(
        db,
        current_user,
        "Accessory Stock OUT",
        {
            "accessory_id": accessory_id,
            "accessory_name": accessory_display_label(accessory),
            "category": accessory.category,
            "branch_id": payload.branch_id,
            "quantity": payload.quantity,
            "reason": reason,
            "dc_number": dc_number,
        },
        payload.branch_id,
    )
    db.commit()
    db.refresh(inventory)
    return inventory


@router.get("/sanitary/{branch_id}", response_model=list[SanitaryInventoryOut])
def list_sanitary_inventory(branch_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    ensure_branch_access(current_user, branch_id)
    return db.scalars(select(SanitaryInventory).where(SanitaryInventory.branch_id == branch_id)).all()


def _sanitary_stock_note(payload: SimpleQuantityRequest) -> str | None:
    # The original sanitary transaction table stores reference details in its notes column.
    details = [value for value in (_clean_dc_number(payload.dc_number), payload.notes) if value]
    return " / ".join(details) or None


@router.post("/sanitary/{sanitary_product_id}/stock-in", response_model=SanitaryInventoryOut)
def sanitary_stock_in(
    sanitary_product_id: int,
    payload: SimpleQuantityRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_branch_access(current_user, payload.branch_id)
    inventory = db.scalar(
        select(SanitaryInventory).where(
            SanitaryInventory.branch_id == payload.branch_id,
            SanitaryInventory.sanitary_product_id == sanitary_product_id,
        ).with_for_update()
    )
    if not inventory:
        inventory = SanitaryInventory(branch_id=payload.branch_id, sanitary_product_id=sanitary_product_id, quantity=0)
        db.add(inventory)
    inventory.quantity += payload.quantity
    db.add(SanitaryStockTransaction(
        user_id=current_user.id,
        branch_id=payload.branch_id,
        sanitary_product_id=sanitary_product_id,
        transaction_type="IN",
        quantity=payload.quantity,
        notes=_sanitary_stock_note(payload),
    ))
    write_audit_log(db, current_user, "Sanitary Stock IN", {"sanitary_product_id": sanitary_product_id, **payload.model_dump()}, payload.branch_id)
    db.commit()
    db.refresh(inventory)
    return inventory


@router.post("/sanitary/{sanitary_product_id}/stock-out", response_model=SanitaryInventoryOut)
def sanitary_stock_out(
    sanitary_product_id: int,
    payload: SimpleQuantityRequest,
    db: Session = Depends(get_db),
    current_user: User = Depends(get_current_user),
):
    ensure_branch_access(current_user, payload.branch_id)
    inventory = db.scalar(
        select(SanitaryInventory).where(
            SanitaryInventory.branch_id == payload.branch_id,
            SanitaryInventory.sanitary_product_id == sanitary_product_id,
        ).with_for_update()
    )
    if not inventory or inventory.quantity < payload.quantity:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Insufficient sanitary stock")

    inventory.quantity -= payload.quantity
    db.add(SanitaryStockTransaction(
        user_id=current_user.id,
        branch_id=payload.branch_id,
        sanitary_product_id=sanitary_product_id,
        transaction_type="OUT",
        quantity=payload.quantity,
        notes=_sanitary_stock_note(payload),
    ))
    write_audit_log(db, current_user, "Sanitary Stock OUT", {"sanitary_product_id": sanitary_product_id, **payload.model_dump()}, payload.branch_id)
    db.commit()
    db.refresh(inventory)
    return inventory
