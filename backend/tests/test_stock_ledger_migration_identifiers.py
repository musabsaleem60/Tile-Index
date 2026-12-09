from importlib import import_module
from io import StringIO
import re

from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy.dialects import postgresql


def test_migration_0016_uses_short_explicit_postgres_identifiers():
    migration = import_module("app.alembic.versions.0016_stock_ledger")
    output = StringIO()
    dialect = postgresql.dialect()
    context = MigrationContext.configure(dialect=dialect, opts={"as_sql": True, "output_buffer": output})
    with Operations.context(context):
        migration.upgrade()
        migration.downgrade()
    ddl = output.getvalue()
    names = re.findall(r"CONSTRAINT ([a-z_]+)", ddl)
    assert set(names) == {"pk_sl_open", "fk_sl_open_branch", "ck_sl_open_cat"}
    for name in names + ["stock_ledger_opening"]:
        dialect.validate_identifier(name)
        assert len(name.encode("utf-8")) <= 63
    assert "DROP TABLE stock_ledger_opening" in ddl
