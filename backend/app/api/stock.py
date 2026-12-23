from fastapi import APIRouter, Depends, HTTPException, Query, status
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.api.deps import get_current_user
from app.db.session import get_db
from app.models.entities import (
    Accessory,
    AccessoryInventory,
    Branch,
    Inventory,
    LoosePcsInventory,
    LoosePcsProduct,
    MasterSanitaryInventory,
    MasterSanitaryProduct,
    Product,
    SanitaryInventory,
    SanitaryProduct,
    User,
)
from app.services.accessory_labels import accessory_display_label
from app.services.tile_pricing import (
    canonical_tile_size,
    load_tile_price_context,
    resolve_tile_price,
    resolve_tile_price_from_context,
)


router = APIRouter(prefix="/stock", tags=["stock"])


@router.get("/overview")
def stock_overview(
    item_type: str = Query("all", pattern="^(all|tiles|accessories|sanitary|loose_pcs|master_sanitary)$"),
    q: str | None = None,
    branch_id: int | None = None,
    grade: str | None = None,
    category: str | None = None,
    include_zero: bool = False,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    branches = db.scalars(select(Branch).order_by(Branch.name)).all()
    search_text = (q or "").strip().lower()
    return {
        "branches": [
            {"id": branch.id, "name": branch.name, "code": branch.code}
            for branch in branches
        ],
        "tiles": _tile_rows(db, branches, search_text, branch_id, grade, include_zero)
        if item_type in ("all", "tiles")
        else [],
        "accessories": _accessory_rows(db, branches, search_text, branch_id, category, include_zero)
        if item_type in ("all", "accessories")
        else [],
        "sanitary": _sanitary_rows(db, branches, search_text, branch_id, include_zero)
        if item_type in ("all", "sanitary")
        else [],
        "loose_pcs": _loose_pcs_rows(db, branches, search_text, branch_id, include_zero)
        if item_type in ("all", "loose_pcs")
        else [],
        "master_sanitary": _master_sanitary_rows(db, branches, search_text, branch_id, include_zero)
        if item_type in ("all", "master_sanitary")
        else [],
    }


@router.get("/item")
def stock_item(
    item_type: str = Query(pattern="^(tile|accessory|sanitary|loose_pcs|master_sanitary)$"),
    product_id: int | None = None,
    accessory_id: int | None = None,
    sanitary_product_id: int | None = None,
    loose_pcs_product_id: int | None = None,
    master_sanitary_product_id: int | None = None,
    grade: str | None = None,
    db: Session = Depends(get_db),
    _: User = Depends(get_current_user),
):
    branches = db.scalars(select(Branch).order_by(Branch.name)).all()
    if item_type == "tile":
        if product_id is None or not grade:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="product_id and grade are required for tile stock",
            )
        product = db.get(Product, product_id)
        if not product or not product.active:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Product not found")
        return {
            "branches": _branch_rows(branches),
            "item": _tile_item_row(db, branches, product, grade),
        }

    if item_type == "sanitary":
        if sanitary_product_id is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="sanitary_product_id is required for sanitary stock",
            )
        product = db.get(SanitaryProduct, sanitary_product_id)
        if not product:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Sanitary product not found")
        return {
            "branches": _branch_rows(branches),
            "item": _sanitary_item_row(db, branches, product),
        }

    if item_type == "loose_pcs":
        if loose_pcs_product_id is None:
            raise HTTPException(status_code=400, detail="loose_pcs_product_id is required")
        product = db.get(LoosePcsProduct, loose_pcs_product_id)
        if not product:
            raise HTTPException(status_code=404, detail="Loose Pcs product not found")
        return {"branches": _branch_rows(branches), "item": _loose_pcs_item_row(db, branches, product)}

    if item_type == "master_sanitary":
        if master_sanitary_product_id is None:
            raise HTTPException(status_code=400, detail="master_sanitary_product_id is required")
        product = db.get(MasterSanitaryProduct, master_sanitary_product_id)
        if not product:
            raise HTTPException(status_code=404, detail="Master Sanitary product not found")
        return {"branches": _branch_rows(branches), "item": _master_sanitary_item_row(db, branches, product)}

    if accessory_id is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="accessory_id is required for accessory stock",
        )
    accessory = db.get(Accessory, accessory_id)
    if not accessory or not accessory.active:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Accessory not found")
    return {
        "branches": _branch_rows(branches),
        "item": _accessory_item_row(db, branches, accessory),
    }


def _branch_rows(branches):
    return [
        {"id": branch.id, "name": branch.name, "code": branch.code}
        for branch in branches
    ]


def _tile_item_row(db: Session, branches, product: Product, grade: str):
    price = resolve_tile_price(db, product, grade)
    inventory_rows = db.scalars(
        select(Inventory).where(
            Inventory.product_id == product.id,
            Inventory.grade == grade,
        )
    ).all()
    inventory_by_branch = {inv.branch_id: inv for inv in inventory_rows}
    branch_rows = []
    total_boxes = 0
    total_loose = 0
    for branch in branches:
        inv = inventory_by_branch.get(branch.id)
        boxes = int(inv.boxes if inv else 0)
        loose = int(inv.loose_pieces if inv else 0)
        pieces = boxes * int(product.pieces_per_box or 0) + loose
        total_boxes += boxes
        total_loose += loose
        branch_rows.append({
            "branch_id": branch.id,
            "branch_name": branch.name,
            "boxes": boxes,
            "loose_pieces": loose,
            "total_pieces": pieces,
            "rate_per_sqm": price.rate_per_sqm if price else None,
            "rate_per_box": price.rate_per_box if price else None,
            "rate_per_piece": price.rate_per_piece if price else None,
            "rate_source": price.source if price else None,
            "rate_missing": price is None,
        })

    return {
        "kind": "tile",
        "product_id": product.id,
        "product": product.name,
        "size": product.tile_size,
        "grade": grade,
        "pieces_per_box": product.pieces_per_box,
        "rate_per_sqm": price.rate_per_sqm if price else None,
        "rate_per_box": price.rate_per_box if price else None,
        "rate_per_piece": price.rate_per_piece if price else None,
        "rate_source": price.source if price else None,
        "rate_missing": price is None,
        "total_boxes": total_boxes,
        "total_loose_pieces": total_loose,
        "total_pieces": total_boxes * int(product.pieces_per_box or 0) + total_loose,
        "branches": branch_rows,
    }


def _accessory_item_row(db: Session, branches, accessory: Accessory):
    inventory_rows = db.scalars(
        select(AccessoryInventory).where(AccessoryInventory.accessory_id == accessory.id)
    ).all()
    inventory_by_branch = {inv.branch_id: inv for inv in inventory_rows}
    branch_rows = []
    total_quantity = 0
    for branch in branches:
        inv = inventory_by_branch.get(branch.id)
        quantity = int(inv.quantity if inv else 0)
        total_quantity += quantity
        branch_rows.append({
            "branch_id": branch.id,
            "branch_name": branch.name,
            "quantity": quantity,
        })

    return {
        "kind": "accessory",
        "accessory_id": accessory.id,
        "product": accessory_display_label(accessory),
        "category": accessory.category,
        "unit_price": float(accessory.unit_price or 0),
        "total_quantity": total_quantity,
        "branches": branch_rows,
    }


def _sanitary_label(product: SanitaryProduct) -> str:
    return " - ".join(part for part in (
        product.company_name,
        product.product_category,
        product.color,
    ) if part)


def _sanitary_item_row(db: Session, branches, product: SanitaryProduct):
    inventory_rows = db.scalars(
        select(SanitaryInventory).where(SanitaryInventory.sanitary_product_id == product.id)
    ).all()
    inventory_by_branch = {inv.branch_id: inv for inv in inventory_rows}
    branch_rows = []
    total_quantity = 0
    for branch in branches:
        inv = inventory_by_branch.get(branch.id)
        quantity = int(inv.quantity if inv else 0)
        total_quantity += quantity
        branch_rows.append({
            "branch_id": branch.id,
            "branch_name": branch.name,
            "quantity": quantity,
        })
    return {
        "kind": "sanitary",
        "sanitary_product_id": product.id,
        "product": _sanitary_label(product),
        "category": product.product_category,
        "unit_price": float(product.sale_price or 0),
        "total_quantity": total_quantity,
        "branches": branch_rows,
    }


def _loose_pcs_item_row(db: Session, branches, product: LoosePcsProduct):
    inventory = db.scalars(select(LoosePcsInventory).where(LoosePcsInventory.product_id == product.id)).all()
    by_branch = {row.branch_id: row for row in inventory}
    branch_rows = [
        {"branch_id": branch.id, "branch_name": branch.name,
         "quantity": int(by_branch[branch.id].quantity) if branch.id in by_branch else 0}
        for branch in branches
    ]
    return {
        "kind": "loose_pcs", "loose_pcs_product_id": product.id,
        "product": f"{product.name} - {product.size}", "size": product.size,
        "sku": product.sku, "unit_price": float(product.price),
        "total_quantity": sum(row["quantity"] for row in branch_rows),
        "branches": branch_rows,
    }


def _master_sanitary_item_row(db: Session, branches, product: MasterSanitaryProduct):
    inventory = db.scalars(select(MasterSanitaryInventory).where(MasterSanitaryInventory.product_id == product.id)).all()
    by_branch = {row.branch_id: row for row in inventory}
    branch_rows = [
        {"branch_id": branch.id, "branch_name": branch.name,
         "quantity": int(by_branch[branch.id].quantity) if branch.id in by_branch else 0,
         "unit_price": float(by_branch[branch.id].price) if branch.id in by_branch and by_branch[branch.id].price is not None else None}
        for branch in branches
    ]
    return {
        "kind": "master_sanitary", "master_sanitary_product_id": product.id,
        "product": f"{product.name} - {product.color}", "color": product.color,
        "sku": product.sku, "unit_price": None,
        "total_quantity": sum(row["quantity"] for row in branch_rows), "branches": branch_rows,
    }


def _tile_rows(db: Session, branches, search_text: str, branch_id: int | None, grade_filter: str | None, include_zero: bool):
    products = db.scalars(select(Product).where(Product.active.is_(True)).order_by(Product.name, Product.tile_size)).all()
    price_context = load_tile_price_context(db)
    grades_by_size: dict[str, set[str]] = {}
    for tile_size, rate_grade in price_context.card_rates:
        grades_by_size.setdefault(tile_size, set()).add(rate_grade)

    inventory_rows = db.scalars(select(Inventory)).all()
    inventory_by_key: dict[tuple[int, str, int], Inventory] = {}
    inventory_grades_by_product: dict[int, set[str]] = {}
    for inv in inventory_rows:
        inventory_by_key[(inv.product_id, inv.grade, inv.branch_id)] = inv
        inventory_grades_by_product.setdefault(inv.product_id, set()).add(inv.grade)

    rows = []
    for product in products:
        if search_text and search_text not in product.name.lower() and search_text not in product.tile_size.lower():
            continue
        size = canonical_tile_size(product.tile_size, price_context.sizes)
        grades = sorted(
            grades_by_size.get(product.tile_size, set())
            | grades_by_size.get(size, set())
            | inventory_grades_by_product.get(product.id, set())
        )
        if grade_filter:
            grades = [g for g in grades if g == grade_filter]
        for grade in grades:
            price = resolve_tile_price_from_context(price_context, product, grade)
            branch_rows = []
            total_boxes = 0
            total_loose = 0
            selected_branch_has_stock = branch_id is None
            for branch in branches:
                inv = inventory_by_key.get((product.id, grade, branch.id))
                boxes = int(inv.boxes if inv else 0)
                loose = int(inv.loose_pieces if inv else 0)
                pieces = boxes * int(product.pieces_per_box or 0) + loose
                total_boxes += boxes
                total_loose += loose
                if branch_id == branch.id and pieces > 0:
                    selected_branch_has_stock = True
                branch_rows.append({
                    "branch_id": branch.id,
                    "branch_name": branch.name,
                    "boxes": boxes,
                    "loose_pieces": loose,
                    "total_pieces": pieces,
                    "rate_per_sqm": price.rate_per_sqm if price else None,
                    "rate_per_box": price.rate_per_box if price else None,
                    "rate_per_piece": price.rate_per_piece if price else None,
                    "rate_source": price.source if price else None,
                    "rate_missing": price is None,
                })

            total_pieces = total_boxes * int(product.pieces_per_box or 0) + total_loose
            if not include_zero and total_pieces <= 0:
                continue
            if branch_id is not None and not include_zero and not selected_branch_has_stock:
                continue

            rows.append({
                "kind": "tile",
                "product_id": product.id,
                "product": product.name,
                "size": product.tile_size,
                "grade": grade,
                "pieces_per_box": product.pieces_per_box,
                "rate_per_sqm": price.rate_per_sqm if price else None,
                "rate_per_box": price.rate_per_box if price else None,
                "rate_per_piece": price.rate_per_piece if price else None,
                "rate_source": price.source if price else None,
                "rate_missing": price is None,
                "total_boxes": total_boxes,
                "total_loose_pieces": total_loose,
                "total_pieces": total_pieces,
                "branches": branch_rows,
            })
    return rows


def _accessory_rows(db: Session, branches, search_text: str, branch_id: int | None, category_filter: str | None, include_zero: bool):
    accessories = db.scalars(select(Accessory).where(Accessory.active.is_(True)).order_by(Accessory.category, Accessory.company, Accessory.product_name, Accessory.colour, Accessory.size)).all()
    inventory_rows = db.scalars(select(AccessoryInventory)).all()
    inventory_by_key: dict[tuple[int, int], AccessoryInventory] = {}
    for inv in inventory_rows:
        inventory_by_key[(inv.accessory_id, inv.branch_id)] = inv

    rows = []
    for accessory in accessories:
        label = accessory_display_label(accessory)
        if category_filter and accessory.category != category_filter:
            continue
        if search_text and search_text not in label.lower() and search_text not in (accessory.category or "").lower():
            continue

        branch_rows = []
        total_quantity = 0
        selected_branch_has_stock = branch_id is None
        for branch in branches:
            inv = inventory_by_key.get((accessory.id, branch.id))
            quantity = int(inv.quantity if inv else 0)
            total_quantity += quantity
            if branch_id == branch.id and quantity > 0:
                selected_branch_has_stock = True
            branch_rows.append({
                "branch_id": branch.id,
                "branch_name": branch.name,
                "quantity": quantity,
            })

        if not include_zero and total_quantity <= 0:
            continue
        if branch_id is not None and not include_zero and not selected_branch_has_stock:
            continue

        rows.append({
            "kind": "accessory",
            "accessory_id": accessory.id,
            "product": label,
            "category": accessory.category,
            "unit_price": float(accessory.unit_price or 0),
            "total_quantity": total_quantity,
            "branches": branch_rows,
        })
    return rows


def _sanitary_rows(db: Session, branches, search_text: str, branch_id: int | None, include_zero: bool):
    products = db.scalars(
        select(SanitaryProduct).order_by(
            SanitaryProduct.company_name,
            SanitaryProduct.product_category,
            SanitaryProduct.color,
        )
    ).all()
    inventory_rows = db.scalars(select(SanitaryInventory)).all()
    inventory_by_key = {
        (inv.sanitary_product_id, inv.branch_id): inv for inv in inventory_rows
    }
    rows = []
    for product in products:
        label = _sanitary_label(product)
        if search_text and search_text not in label.lower() and search_text not in product.sku.lower():
            continue
        branch_rows = []
        total_quantity = 0
        selected_branch_has_stock = branch_id is None
        for branch in branches:
            inv = inventory_by_key.get((product.id, branch.id))
            quantity = int(inv.quantity if inv else 0)
            total_quantity += quantity
            if branch_id == branch.id and quantity > 0:
                selected_branch_has_stock = True
            branch_rows.append({
                "branch_id": branch.id,
                "branch_name": branch.name,
                "quantity": quantity,
            })
        if not include_zero and total_quantity <= 0:
            continue
        if branch_id is not None and not include_zero and not selected_branch_has_stock:
            continue
        rows.append({
            "kind": "sanitary",
            "sanitary_product_id": product.id,
            "product": label,
            "category": product.product_category,
            "sku": product.sku,
            "unit_price": float(product.sale_price or 0),
            "total_quantity": total_quantity,
            "branches": branch_rows,
        })
    return rows


def _loose_pcs_rows(db: Session, branches, search_text: str, branch_id: int | None, include_zero: bool):
    products = db.scalars(select(LoosePcsProduct).order_by(LoosePcsProduct.name, LoosePcsProduct.size)).all()
    inventory = db.scalars(select(LoosePcsInventory)).all()
    by_key = {(row.product_id, row.branch_id): row for row in inventory}
    rows = []
    for product in products:
        label = f"{product.name} - {product.size}"
        if search_text and all(search_text not in value.lower() for value in (label, product.sku)):
            continue
        branch_rows = [
            {"branch_id": branch.id, "branch_name": branch.name,
             "quantity": int(by_key[(product.id, branch.id)].quantity) if (product.id, branch.id) in by_key else 0}
            for branch in branches
        ]
        total = sum(row["quantity"] for row in branch_rows)
        if not include_zero and (total <= 0 or branch_id is not None and not any(
            row["branch_id"] == branch_id and row["quantity"] > 0 for row in branch_rows
        )):
            continue
        rows.append({
            "kind": "loose_pcs", "loose_pcs_product_id": product.id,
            "product": label, "size": product.size, "sku": product.sku,
            "unit_price": float(product.price), "total_quantity": total,
            "branches": branch_rows,
        })
    return rows


def _master_sanitary_rows(db: Session, branches, search_text: str, branch_id: int | None, include_zero: bool):
    products = db.scalars(select(MasterSanitaryProduct).order_by(MasterSanitaryProduct.name, MasterSanitaryProduct.color)).all()
    inventory = db.scalars(select(MasterSanitaryInventory)).all()
    by_key = {(row.product_id, row.branch_id): row for row in inventory}
    rows = []
    for product in products:
        label = f"{product.name} - {product.color}"
        if search_text and all(search_text not in value.lower() for value in (label, product.sku)):
            continue
        branch_rows = [
            {"branch_id": branch.id, "branch_name": branch.name,
             "quantity": int(by_key[(product.id, branch.id)].quantity) if (product.id, branch.id) in by_key else 0,
             "unit_price": float(by_key[(product.id, branch.id)].price) if (product.id, branch.id) in by_key and by_key[(product.id, branch.id)].price is not None else None}
            for branch in branches
        ]
        total = sum(row["quantity"] for row in branch_rows)
        if not include_zero and (total <= 0 or branch_id is not None and not any(
            row["branch_id"] == branch_id and row["quantity"] > 0 for row in branch_rows
        )):
            continue
        rows.append({
            "kind": "master_sanitary", "master_sanitary_product_id": product.id,
            "product": label, "color": product.color, "sku": product.sku,
            "unit_price": None, "total_quantity": total, "branches": branch_rows,
        })
    return rows
