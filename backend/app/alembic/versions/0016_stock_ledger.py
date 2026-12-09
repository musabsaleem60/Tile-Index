"""Store a one-time stock ledger opening snapshot.

Revision ID: 0016_stock_ledger
Revises: 0015_master_sanitary
"""

from alembic import op
import sqlalchemy as sa


revision = "0016_stock_ledger"
down_revision = "0015_master_sanitary"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "stock_ledger_opening",
        sa.Column("category", sa.String(24), nullable=False),
        sa.Column("branch_id", sa.Integer(), nullable=False),
        sa.Column("product_id", sa.Integer(), nullable=False),
        sa.Column("grade", sa.String(80), server_default="", nullable=False),
        sa.Column("opening_qty", sa.BigInteger(), nullable=False),
        sa.Column("as_of", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("category", "product_id", "branch_id", "grade", name="pk_sl_open"),
        sa.ForeignKeyConstraint(["branch_id"], ["branches.id"], name="fk_sl_open_branch"),
        sa.CheckConstraint(
            "category IN ('tile', 'accessory', 'loose_pcs', 'sanitary', 'master_sanitary')",
            name="ck_sl_open_cat",
        ),
    )


def downgrade():
    op.drop_table("stock_ledger_opening")
