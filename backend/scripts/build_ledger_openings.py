"""Preview once, then store the opening snapshot with --apply after approval."""

import argparse
from collections import defaultdict
from datetime import datetime, timezone
import os
from pathlib import Path
import sys

from sqlalchemy import DateTime, bindparam, create_engine, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import SQLAlchemyError


sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app.services.stock_ledger import CATEGORIES, RECONCILE, parameters, query  # noqa: E402


def snapshot(connection, *, apply=False, force=False):
    if connection.dialect.name == "postgresql":
        if apply:
            connection.execute(text("LOCK TABLE stock_ledger_opening IN EXCLUSIVE MODE"))
        else:
            connection.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ READ ONLY"))
    elif apply:
        connection.exec_driver_sql("BEGIN IMMEDIATE")

    if apply and not force:
        if connection.execute(text("SELECT 1 FROM stock_ledger_opening LIMIT 1")).first():
            raise ValueError("Openings already exist. Use --force only to replace the snapshot.")

    as_of = datetime.now(timezone.utc)
    rows = [dict(row) for row in query(connection, "WITH " + RECONCILE, parameters()).mappings()]
    if apply:
        if not rows:
            raise ValueError("There is no inventory or movement history to snapshot.")
        if force:
            connection.execute(text("DELETE FROM stock_ledger_opening"))
        insert = text("""
            INSERT INTO stock_ledger_opening (category, branch_id, product_id, grade, opening_qty, as_of)
            VALUES (:category, :branch_id, :product_id, :grade, :opening_qty, :as_of)
        """).bindparams(bindparam("as_of", type_=DateTime(timezone=True)))
        connection.execute(insert, [dict(row, as_of=as_of) for row in rows])
    return as_of, rows


def print_report(rows, branches):
    groups = defaultdict(lambda: defaultdict(list))
    for row in rows:
        groups[row["category"], row["branch"]][row["product_id"]].append(row)
    for category in CATEGORIES:
        for branch in branches:
            groups[category, branch]

    for (category, branch), products in sorted(groups.items()):
        affected = [[row for row in grades if row["opening_qty"]] for grades in products.values()]
        gaps = [rows for rows in affected if rows]
        negatives = sum(any(row["opening_qty"] < 0 for row in grades) for grades in gaps)
        odd = sum(any(
            row["opening_qty"] % row["pack"] if row["pack"] else row["opening_qty"] for row in grades
        ) for grades in gaps) if category == "tile" else 0
        print(
            f"{CATEGORIES[category]} | {branch} | products {len(products)} | exact {len(products) - len(gaps)}"
            f" | gaps {len(gaps)} | negative {negatives} | partial-box or invalid pack {odd}"
        )
        biggest = sorted(
            (row for grades in gaps for row in grades),
            key=lambda row: (-abs(row["opening_qty"]), row["product_id"], row["grade"]),
        )[:5]
        for row in biggest:
            grade = f" / {row['grade']}" if row["grade"] else ""
            print(f"  {row['product']}{grade} | {row['opening_qty']:+d} pieces")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Report only (the default)")
    mode.add_argument("--apply", action="store_true", help="Write opening quantities after approval")
    parser.add_argument("--force", action="store_true", help="Replace an existing snapshot with --apply")
    args = parser.parse_args()
    if args.force and not args.apply:
        parser.error("--force requires --apply")
    if not os.environ.get("DATABASE_URL"):
        parser.error("Set DATABASE_URL for the intended database")
    url = make_url(os.environ["DATABASE_URL"])
    if url.drivername in {"postgres", "postgresql"}:
        url = url.set(drivername="postgresql+psycopg")
    engine = create_engine(url)
    try:
        with engine.begin() as connection:
            as_of, rows = snapshot(connection, apply=args.apply, force=args.force)
            branches = connection.execute(text("SELECT name FROM branches ORDER BY name")).scalars().all()
    except ValueError as exc:
        parser.exit(1, str(exc) + "\n")
    except SQLAlchemyError as exc:
        parser.exit(1, f"Opening snapshot failed ({type(exc).__name__}). Check the connection and migration.\n")
    finally:
        engine.dispose()
    print(f"{'APPLIED' if args.apply else 'DRY RUN'} | {as_of.isoformat()}")
    print_report(rows, branches)


if __name__ == "__main__":
    main()
