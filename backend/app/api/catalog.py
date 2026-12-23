from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import or_, select
from sqlalchemy.orm import Session
from app.api.deps import get_current_user, require_product_manager
from app.db.session import get_db
from app.models.entities import (
    Accessory, AccessoryInventory, Branch, Inventory, Product, SanitaryInventory,
    SanitaryProduct, StockTransaction, User,
)
from app.schemas.common import (
    AccessoryIn,
    AccessoryOut,
    BranchOut,
    ProductIn,
    ProductOut,
    SanitaryProductIn,
    SanitaryProductOut,
)
from app.services.audit import write_audit_log
from app.services.tile_pricing import registered_tile_size


router = APIRouter(prefix="/catalog", tags=["catalog"])


def next_sanitary_sku(db: Session) -> str:
    highest = 0
    for sku in db.scalars(select(SanitaryProduct.sku).where(SanitaryProduct.sku.like("SAN-%"))):
        suffix = sku.removeprefix("SAN-")
        if suffix.isdigit():
            highest = max(highest, int(suffix))
    return f"SAN-{highest + 1:06d}"


@router.get("/branches", response_model=list[BranchOut])
def list_branches(db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    query = select(Branch).order_by(Branch.name)
    if current_user.role == "employee" and current_user.branch_id is not None:
        query = query.where(Branch.id == current_user.branch_id)
    return db.scalars(query).all()


@router.get("/products", response_model=list[ProductOut])
def list_products(db: Session = Depends(get_db), _: User = Depends(get_current_user)):
    return db.scalars(select(Product).order_by(Product.name, Product.tile_size)).all()


@router.post("/products", response_model=ProductOut, dependencies=[Depends(require_product_manager)])
def create_product(payload: ProductIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    values = payload.model_dump()
    values["tile_size"] = registered_tile_size(db, payload.tile_size)
    product = Product(**values)
    db.add(product)
    db.flush()
    write_audit_log(db, current_user, "Product Added", values, current_user.branch_id, product_id=product.id)
    db.commit()
    db.refresh(product)
    return product


@router.put("/products/{product_id}", response_model=ProductOut, dependencies=[Depends(require_product_manager)])
def update_product(product_id: int, payload: ProductIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    product = db.get(Product, product_id, with_for_update=True)
    if not product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    if product.pieces_per_box != payload.pieces_per_box:
        has_stock = db.scalar(select(Inventory.id).where(
            Inventory.product_id == product_id, or_(Inventory.boxes != 0, Inventory.loose_pieces != 0),
        ).limit(1))
        has_history = db.scalar(select(StockTransaction.id).where(StockTransaction.product_id == product_id).limit(1))
        if has_stock or has_history:
            raise HTTPException(status_code=409, detail="Pieces per box cannot change after stock has been recorded")
    values = payload.model_dump()
    values["tile_size"] = registered_tile_size(db, payload.tile_size)
    previous_size = product.tile_size
    for key, value in values.items():
        setattr(product, key, value)
    write_audit_log(
        db, current_user, "Product Edited",
        {"product_id": product_id, **values, "old_tile_size": previous_size, "new_tile_size": product.tile_size},
        current_user.branch_id, product_id=product_id,
    )
    db.commit()
    db.refresh(product)
    return product


@router.delete("/products/{product_id}", dependencies=[Depends(require_product_manager)])
def delete_product(product_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    product = db.get(Product, product_id)
    if not product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
    write_audit_log(db, current_user, "Product Deleted", {"product_id": product_id, "name": product.name}, current_user.branch_id, product_id=product_id)
    db.delete(product)
    db.commit()
    return {"status": "deleted"}


@router.get("/accessories", response_model=list[AccessoryOut])
def list_accessories(
    include_inactive: bool = False,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    query = select(Accessory)
    if not include_inactive:
        query = query.where(Accessory.active.is_(True))
    return db.scalars(
        query.order_by(
            Accessory.category,
            Accessory.company.nullsfirst(),
            Accessory.product_name.nullsfirst(),
            Accessory.colour.nullsfirst(),
            Accessory.size.nullsfirst(),
        )
    ).all()


@router.post("/accessories", response_model=AccessoryOut, dependencies=[Depends(require_product_manager)])
def create_accessory(payload: AccessoryIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    accessory = Accessory(**payload.model_dump())
    db.add(accessory)
    db.flush()
    write_audit_log(db, current_user, "Accessory Added", payload.model_dump(), current_user.branch_id, accessory_id=accessory.id)
    db.commit()
    db.refresh(accessory)
    return accessory


@router.put("/accessories/{accessory_id}", response_model=AccessoryOut, dependencies=[Depends(require_product_manager)])
def update_accessory(accessory_id: int, payload: AccessoryIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    accessory = db.get(Accessory, accessory_id)
    if not accessory:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Accessory not found")
    for key, value in payload.model_dump().items():
        setattr(accessory, key, value)
    write_audit_log(db, current_user, "Accessory Edited", {"accessory_id": accessory_id, **payload.model_dump()}, current_user.branch_id, accessory_id=accessory_id)
    db.commit()
    db.refresh(accessory)
    return accessory


@router.delete("/accessories/{accessory_id}", dependencies=[Depends(require_product_manager)])
def delete_accessory(accessory_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    accessory = db.get(Accessory, accessory_id, with_for_update=True)
    if not accessory:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Accessory not found")
    quantities = db.scalars(select(AccessoryInventory.quantity).where(
        AccessoryInventory.accessory_id == accessory_id,
    ).with_for_update()).all()
    if any(quantities):
        raise HTTPException(status_code=409, detail="Remove remaining stock before deleting this accessory")
    write_audit_log(db, current_user, "Accessory Deleted", {"accessory_id": accessory_id, "name": accessory.name}, current_user.branch_id, accessory_id=accessory_id)
    db.delete(accessory)
    db.commit()
    return {"status": "deleted"}


@router.get("/sanitary", response_model=list[SanitaryProductOut])
def list_sanitary_products(
    company: str | None = None,
    category: str | None = None,
    color: str | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    query = select(SanitaryProduct)
    if company:
        query = query.where(SanitaryProduct.company_name == company)
    if category:
        query = query.where(SanitaryProduct.product_category == category)
    if color:
        query = query.where(SanitaryProduct.color == color)
    return db.scalars(query.order_by(SanitaryProduct.company_name, SanitaryProduct.product_category, SanitaryProduct.color)).all()


@router.post("/sanitary", response_model=SanitaryProductOut, dependencies=[Depends(require_product_manager)])
def create_sanitary_product(payload: SanitaryProductIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    product = SanitaryProduct(**payload.model_dump(), purchase_price=0, sku=next_sanitary_sku(db))
    db.add(product)
    db.flush()
    write_audit_log(
        db,
        current_user,
        "Sanitary Product Added",
        {**payload.model_dump(), "sku": product.sku},
        current_user.branch_id,
        sanitary_product_id=product.id,
    )
    db.commit()
    db.refresh(product)
    return product


@router.put("/sanitary/{sanitary_product_id}", response_model=SanitaryProductOut, dependencies=[Depends(require_product_manager)])
def update_sanitary_product(sanitary_product_id: int, payload: SanitaryProductIn, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    product = db.get(SanitaryProduct, sanitary_product_id)
    if not product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sanitary product not found")
    for key, value in payload.model_dump().items():
        setattr(product, key, value)
    write_audit_log(db, current_user, "Sanitary Product Edited", {"sanitary_product_id": sanitary_product_id, **payload.model_dump()}, current_user.branch_id, sanitary_product_id=sanitary_product_id)
    db.commit()
    db.refresh(product)
    return product


@router.delete("/sanitary/{sanitary_product_id}", dependencies=[Depends(require_product_manager)])
def delete_sanitary_product(sanitary_product_id: int, db: Session = Depends(get_db), current_user: User = Depends(get_current_user)):
    product = db.get(SanitaryProduct, sanitary_product_id, with_for_update=True)
    if not product:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sanitary product not found")
    quantities = db.scalars(select(SanitaryInventory.quantity).where(
        SanitaryInventory.sanitary_product_id == sanitary_product_id,
    ).with_for_update()).all()
    if any(quantities):
        raise HTTPException(status_code=409, detail="Remove remaining stock before deleting this product")
    write_audit_log(db, current_user, "Sanitary Product Deleted", {"sanitary_product_id": sanitary_product_id, "sku": product.sku}, current_user.branch_id, sanitary_product_id=sanitary_product_id)
    db.delete(product)
    db.commit()
    return {"status": "deleted"}
