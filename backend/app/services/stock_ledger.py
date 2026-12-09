"""Read stock movements and compute balances in pieces on both database engines."""

from sqlalchemy import DateTime, Integer, String, bindparam, text


CATEGORIES = {
    "tile": "Tiles",
    "accessory": "Accessories",
    "loose_pcs": "Loose Pcs",
    "sanitary": "Sanitary",
    "master_sanitary": "Master Sanitary",
}
MOVEMENTS = ("Stock In", "Stock Out", "Sale", "Void", "Return", "Exchange In", "Exchange Out", "Opening")


def _product_id(alias):
    return (
        f"COALESCE({alias}.product_id, {alias}.accessory_id, {alias}.sanitary_product_id, "
        f"{alias}.loose_pcs_product_id, {alias}.master_sanitary_product_id)"
    )


def _grade(alias):
    return f"CASE WHEN {alias}.item_type = 'tile' THEN COALESCE({alias}.grade, '') ELSE '' END"


def _quantity(alias, pack, boxes="boxes", pieces="loose_pieces", quantity="quantity"):
    return (
        f"CASE WHEN {alias}.item_type = 'tile' THEN "
        f"CAST({alias}.{boxes} AS BIGINT) * {pack} + {alias}.{pieces} ELSE {alias}.{quantity} END"
    )


CATALOG = """
catalog_all AS (
    SELECT 'tile' AS category, id AS product_id,
        name || ' / ' || tile_size || COALESCE(' / ' || item_code, '') AS product,
        pieces_per_box AS pack
    FROM products
    UNION ALL
    SELECT 'accessory', id, COALESCE(NULLIF(product_name, ''), name)
        || COALESCE(' / ' || NULLIF(company, ''), '')
        || COALESCE(' / ' || NULLIF(colour, ''), '') || COALESCE(' / ' || NULLIF(size, ''), '')
        || COALESCE(' / ' || NULLIF(weight, ''), '') || COALESCE(' / ' || NULLIF(product_type, ''), ''), 1
    FROM accessories
    UNION ALL
    SELECT 'loose_pcs', id, name || ' / ' || size || ' / ' || sku, 1 FROM loose_pcs_products
    UNION ALL
    SELECT 'sanitary', id, company_name || ' / ' || product_category || ' / ' || color || ' / ' || sku, 1
    FROM sanitary_products
    UNION ALL
    SELECT 'master_sanitary', id, name || ' / ' || color || ' / ' || sku, 1 FROM master_sanitary_products
),
catalog AS (
    SELECT * FROM catalog_all c
    WHERE (:category IS NULL OR c.category = :category)
      AND (:product_id IS NULL OR c.product_id = :product_id)
      AND (
        :search IS NULL OR LOWER(c.product) LIKE :search ESCAPE '!'
        OR (c.category = 'tile' AND EXISTS (
            SELECT 1 FROM product_client_codes pc
            WHERE pc.product_id = c.product_id AND LOWER(pc.client_code) LIKE :search ESCAPE '!'
        ))
      )
)
"""

BASE = CATALOG + f""",
branches_visible AS (
    SELECT id, name FROM branches WHERE :branch_id IS NULL OR id = :branch_id
),
live_all AS (
    SELECT 'tile' AS category, i.branch_id, i.product_id, i.grade,
        CAST(i.boxes AS BIGINT) * p.pieces_per_box + i.loose_pieces AS qty
    FROM inventory i JOIN products p ON p.id = i.product_id
    UNION ALL
    SELECT 'accessory', branch_id, accessory_id, '', quantity FROM accessories_inventory
    UNION ALL
    SELECT 'sanitary', branch_id, sanitary_product_id, '', quantity FROM sanitary_inventory
    UNION ALL
    SELECT 'loose_pcs', branch_id, product_id, '', quantity FROM loose_pcs_inventory
    UNION ALL
    SELECT 'master_sanitary', branch_id, product_id, '', quantity FROM master_sanitary_inventory
),
live AS (
    SELECT l.* FROM live_all l JOIN catalog c ON c.category = l.category AND c.product_id = l.product_id
    JOIN branches_visible b ON b.id = l.branch_id
    WHERE :grade IS NULL OR l.grade = :grade
),
invoice_lines AS (
    SELECT x.id, h.id AS invoice_id, h.invoice_number, h.branch_id AS selling_branch, h.invoice_date,
        h.user_id, h.status, h.voided_at, h.voided_by_user_id, h.void_reason,
        x.item_type AS category, {_product_id("x")} AS product_id, {_grade("x")} AS grade,
        COALESCE(x.source_branch_id, h.branch_id) AS branch_id, {_quantity("x", "c.pack")} AS qty,
        x.unit_price, x.rate_per_box, x.rate_per_piece, x.line_total, x.boxes, x.loose_pieces,
        COALESCE(x.boxes_from_boxes, x.boxes) AS boxes_used,
        COALESCE(x.pieces_from_loose, x.loose_pieces) AS pieces_used, c.pack
    FROM invoice_items x JOIN invoices h ON h.id = x.invoice_id
    JOIN catalog c ON c.category = x.item_type AND c.product_id = {_product_id("x")}
),
document_all AS (
    SELECT category, product_id, grade, branch_id, invoice_date AS occurred_at, user_id,
        'Sale' AS movement, -qty AS delta, invoice_number AS reference,
        'Invoice sale ' || invoice_number ||
            CASE WHEN branch_id = selling_branch THEN '' ELSE ' sold by ' || b.name END AS mirror_note,
        'Invoice: ' || invoice_number AS legacy_note,
        invoice_lines.id AS source_id, 'sale' AS source,
        CASE WHEN category = 'tile' THEN NULL ELSE unit_price END AS unit_price,
        CASE WHEN category = 'tile' THEN rate_per_box END AS rate_per_box,
        CASE WHEN category = 'tile' THEN rate_per_piece END AS rate_per_piece, line_total
    FROM invoice_lines JOIN branches b ON b.id = selling_branch
    UNION ALL
    SELECT category, product_id, grade, branch_id, COALESCE(voided_at, invoice_date), voided_by_user_id,
        'Void', CASE WHEN category = 'tile' THEN CAST(boxes_used AS BIGINT) * pack + pieces_used ELSE qty END,
        invoice_number || COALESCE(' / ' || NULLIF(void_reason, ''), ''),
        'Void invoice ' || invoice_number, NULL, invoice_lines.id, 'void', NULL, NULL, NULL, NULL
    FROM invoice_lines WHERE status = 'void'
    UNION ALL
    SELECT x.category, x.product_id, x.grade, r.source_branch_id, h.return_date, h.user_id,
        CASE WHEN EXISTS (SELECT 1 FROM return_exchange_items e WHERE e.return_id = h.id)
            THEN 'Exchange In' ELSE 'Return' END,
        CASE WHEN x.category = 'tile' THEN CAST(r.boxes_restored_to_boxes AS BIGINT) * x.pack
            + r.pieces_restored_to_loose ELSE r.quantity END,
        h.return_number || ' / ' || x.invoice_number || ' / ' || h.reason,
        'Return ' || h.return_number || ' against invoice ' || x.invoice_number, NULL,
        r.id, 'return', NULL, NULL, NULL, NULL
    FROM invoice_return_items r JOIN invoice_returns h ON h.id = r.return_id
    JOIN invoice_lines x ON x.id = r.invoice_item_id WHERE h.status = 'completed'
    UNION ALL
    SELECT x.item_type, {_product_id("x")}, {_grade("x")}, x.source_branch_id, h.return_date, h.user_id,
        'Exchange Out', -({_quantity("x", "c.pack")}), h.return_number || ' / ' || i.invoice_number || ' / ' || h.reason,
        'Exchange ' || h.return_number || ' against invoice ' || i.invoice_number, NULL, x.id, 'exchange',
        CASE WHEN x.item_type = 'tile' THEN NULL ELSE x.unit_price END,
        CASE WHEN x.item_type = 'tile' THEN x.rate_per_box END,
        CASE WHEN x.item_type = 'tile' THEN x.rate_per_piece END, x.line_total
    FROM return_exchange_items x JOIN invoice_returns h ON h.id = x.return_id
    JOIN invoices i ON i.id = h.invoice_id
    JOIN catalog c ON c.category = x.item_type AND c.product_id = {_product_id("x")}
    WHERE h.status = 'completed'
),
documents AS (
    SELECT d.* FROM document_all d JOIN branches_visible b ON b.id = d.branch_id
    WHERE :grade IS NULL OR d.grade = :grade
),
transaction_all AS (
    SELECT t.item_type AS category, {_product_id("t")} AS product_id, {_grade("t")} AS grade,
        t.branch_id, t.transaction_date AS occurred_at, t.user_id, t.transaction_type AS direction,
        CASE WHEN t.transaction_type = 'OUT' THEN -1 ELSE 1 END * ({_quantity("t", "c.pack")}) AS delta,
        t.notes, COALESCE(t.dc_number, ib.batch_number) AS dc_number,
        t.id AS source_id, 'stock' AS source
    FROM stock_transactions t JOIN catalog c
        ON c.category = t.item_type AND c.product_id = {_product_id("t")}
    LEFT JOIN import_batches ib ON ib.id = t.import_batch_id
    WHERE t.transaction_type IN ('IN', 'OUT')
    UNION ALL
    SELECT 'sanitary', t.sanitary_product_id, '', t.branch_id, t.transaction_date, t.user_id,
        t.transaction_type, CASE WHEN t.transaction_type = 'OUT' THEN -t.quantity ELSE t.quantity END,
        t.notes, NULL, t.id, 'sanitary'
    FROM sanitary_stock_transactions t JOIN catalog c
        ON c.category = 'sanitary' AND c.product_id = t.sanitary_product_id
    WHERE t.transaction_type IN ('IN', 'OUT')
),
transactions AS (
    SELECT t.* FROM transaction_all t JOIN branches_visible b ON b.id = t.branch_id
    WHERE (:grade IS NULL OR t.grade = :grade)
      AND NOT EXISTS (
          SELECT 1 FROM documents d
          WHERE d.category = t.category AND d.product_id = t.product_id AND d.grade = t.grade
            AND d.branch_id = t.branch_id AND d.delta = t.delta
            AND (d.mirror_note = t.notes OR d.legacy_note = t.notes
                OR (d.source = 'sale' AND t.notes LIKE 'Invoice sale % sold by %'
                    AND SUBSTR(t.notes, 1, LENGTH(d.legacy_note) + 13) =
                        'Invoice sale ' || SUBSTR(d.legacy_note, 10) || ' sold by '))
            AND (d.user_id = t.user_id OR d.user_id IS NULL)
      )
      AND NOT (
          t.category = 'sanitary' AND t.source = 'stock' AND EXISTS (
              SELECT 1 FROM transaction_all s
              WHERE s.category = t.category AND s.source = 'sanitary' AND s.product_id = t.product_id
                AND s.branch_id = t.branch_id AND s.user_id = t.user_id AND s.occurred_at = t.occurred_at
                AND s.delta = t.delta AND s.direction = t.direction
                AND COALESCE(s.notes, '') = COALESCE(t.notes, '')
          )
      )
),
recorded AS (
    SELECT category, product_id, grade, branch_id, occurred_at, user_id,
        movement, delta, reference, source_id, source, unit_price, rate_per_box, rate_per_piece, line_total
    FROM documents
    UNION ALL
    SELECT category, product_id, grade, branch_id, occurred_at, user_id,
        CASE WHEN direction = 'IN' THEN 'Stock In' ELSE 'Stock Out' END, delta,
        COALESCE(dc_number || ' / ' || NULLIF(notes, ''), dc_number, notes, ''),
        source_id, source, NULL, NULL, NULL, NULL
    FROM transactions
),
recorded_totals AS (
    SELECT category, product_id, grade, branch_id, CAST(SUM(delta) AS BIGINT) AS qty, MIN(occurred_at) AS first_at
    FROM recorded GROUP BY category, product_id, grade, branch_id
)
"""

RECONCILE = BASE + """,
keys AS (
    SELECT category, product_id, grade, branch_id FROM live
    UNION
    SELECT category, product_id, grade, branch_id FROM recorded_totals
)
SELECT k.*, c.product, c.pack, b.name AS branch, COALESCE(l.qty, 0) AS live_qty,
    COALESCE(r.qty, 0) AS recorded_qty, COALESCE(l.qty, 0) - COALESCE(r.qty, 0) AS opening_qty
FROM keys k JOIN catalog c USING (category, product_id)
JOIN branches_visible b ON b.id = k.branch_id
LEFT JOIN live l USING (category, product_id, grade, branch_id)
LEFT JOIN recorded_totals r USING (category, product_id, grade, branch_id)
ORDER BY k.category, k.branch_id, k.product_id, k.grade
"""

LEDGER = BASE + """,
opening AS (
    SELECT o.* FROM stock_ledger_opening o JOIN catalog c USING (category, product_id)
    JOIN branches_visible b ON b.id = o.branch_id
    WHERE :grade IS NULL OR o.grade = :grade
),
first_movement AS (
    SELECT category, product_id, MIN(first_at) AS occurred_at
    FROM recorded_totals GROUP BY category, product_id
),
entries AS (
    SELECT category, product_id, grade, branch_id, occurred_at, user_id,
        movement, delta, reference, source_id, source, unit_price, rate_per_box, rate_per_piece, line_total,
        1 AS position, NULL AS snapshot_at
    FROM recorded
    UNION ALL
    SELECT o.category, o.product_id, o.grade, o.branch_id, COALESCE(r.occurred_at, o.as_of),
        NULL, 'Opening', o.opening_qty, 'Opening / unrecorded', 0, 'opening', NULL, NULL, NULL, NULL,
        0, o.as_of
    FROM opening o LEFT JOIN first_movement r USING (category, product_id)
    WHERE o.opening_qty <> 0
),
running AS (
    SELECT *,
        CAST(SUM(delta) OVER (
            PARTITION BY category, product_id, branch_id
            ORDER BY occurred_at, position, source, source_id, grade ROWS UNBOUNDED PRECEDING
        ) AS BIGINT) AS branch_balance,
        CAST(SUM(delta) OVER (
            PARTITION BY category, product_id, branch_id, grade
            ORDER BY occurred_at, position, source, source_id ROWS UNBOUNDED PRECEDING
        ) AS BIGINT) AS grade_balance,
        CAST(SUM(delta) OVER (
            PARTITION BY category, product_id
            ORDER BY occurred_at, position, source, source_id, branch_id, grade ROWS UNBOUNDED PRECEDING
        ) AS BIGINT) AS total_balance
    FROM entries
),
visible AS (
    SELECT * FROM running
    WHERE (:date_from IS NULL OR occurred_at >= :date_from)
      AND (:date_to IS NULL OR occurred_at < :date_to)
      AND (:movement IS NULL OR movement = :movement)
)
"""

SUMMARY = LEDGER + """,
keys AS (
    SELECT category, product_id, grade, branch_id FROM live
    UNION SELECT category, product_id, grade, branch_id FROM recorded_totals
    UNION SELECT category, product_id, grade, branch_id FROM opening
),
period AS (
    SELECT category, product_id, grade, branch_id,
        CAST(SUM(CASE WHEN position = 0 OR (:date_from IS NOT NULL AND occurred_at < :date_from)
            THEN delta ELSE 0 END) AS BIGINT) AS opening_qty,
        CAST(SUM(CASE WHEN position = 1 AND delta > 0
            AND (:date_from IS NULL OR occurred_at >= :date_from)
            AND (:date_to IS NULL OR occurred_at < :date_to) THEN delta ELSE 0 END) AS BIGINT) AS qty_in,
        CAST(SUM(CASE WHEN position = 1 AND delta < 0
            AND (:date_from IS NULL OR occurred_at >= :date_from)
            AND (:date_to IS NULL OR occurred_at < :date_to) THEN -delta ELSE 0 END) AS BIGINT) AS qty_out
    FROM entries GROUP BY category, product_id, grade, branch_id
)
SELECT k.*, b.name AS branch, COALESCE(p.opening_qty, 0) AS opening_qty,
    COALESCE(p.qty_in, 0) AS qty_in, COALESCE(p.qty_out, 0) AS qty_out,
    COALESCE(l.qty, 0) AS live_qty, COALESCE(r.qty, 0) + COALESCE(o.opening_qty, 0) AS ledger_qty,
    COALESCE(l.qty, 0) - COALESCE(r.qty, 0) - COALESCE(o.opening_qty, 0) AS difference,
    o.as_of
FROM keys k JOIN branches_visible b ON b.id = k.branch_id
LEFT JOIN live l USING (category, product_id, grade, branch_id)
LEFT JOIN recorded_totals r USING (category, product_id, grade, branch_id)
LEFT JOIN opening o USING (category, product_id, grade, branch_id)
LEFT JOIN period p USING (category, product_id, grade, branch_id)
ORDER BY b.name, k.grade
"""

ENTRY_SELECT = """
SELECT v.*, c.product, c.pack, b.name AS branch, u.username,
    CASE WHEN delta > 0 THEN delta ELSE 0 END AS qty_in,
    CASE WHEN delta < 0 THEN -delta ELSE 0 END AS qty_out
FROM visible v JOIN catalog c USING (category, product_id)
JOIN branches_visible b ON b.id = v.branch_id
LEFT JOIN users u ON u.id = v.user_id
"""


def parameters(**filters):
    values = dict.fromkeys(("category", "product_id", "branch_id", "grade", "search", "date_from", "date_to", "movement"))
    values.update(filters)
    search = values["search"]
    if search:
        escaped = search.strip().lower().replace("!", "!!").replace("%", "!%").replace("_", "!_")
        values["search"] = f"%{escaped}%"
    return values


def query(db, sql, params):
    statement = text(sql)
    bind_types = {
        "category": String(), "product_id": Integer(), "branch_id": Integer(), "grade": String(),
        "search": String(), "date_from": DateTime(timezone=True), "date_to": DateTime(timezone=True),
        "movement": String(),
    }
    dialect = db.dialect if hasattr(db, "dialect") else db.get_bind().dialect
    if dialect.name == "sqlite":
        params = params.copy()
        for name in ("date_from", "date_to"):
            bind_types[name] = String()
            if params[name] is not None:
                # SQLite server defaults store seconds without the ORM's fractional suffix.
                params[name] = params[name].strftime("%Y-%m-%d %H:%M:%S")
    statement = statement.bindparams(*(bindparam(name, type_=kind) for name, kind in bind_types.items() if f":{name}" in sql))
    return db.execute(statement, params)


def entries(db, params, *, newest=True, limit=None, offset=0):
    direction = "DESC" if newest else "ASC"
    order = ", ".join(f"v.{name} {direction}" for name in (
        "occurred_at", "position", "source", "source_id", "branch_id", "grade", "category", "product_id",
    ))
    sql = "WITH " + LEDGER + ENTRY_SELECT + " ORDER BY " + order
    if limit is not None:
        sql += " LIMIT :limit OFFSET :offset"
        params = dict(params, limit=limit, offset=offset)
    return query(db, sql, params).mappings()


def display_quantity(quantity, category, pack):
    if category != "tile" or not pack:
        return str(quantity)
    boxes, pieces = divmod(abs(quantity), pack)
    units = f"{boxes} bx + {pieces} pc"
    return f"-({units})" if quantity < 0 else units
