from alembic import op
from sqlalchemy import inspect

from workbench.db import Base
from workbench.migrations import _step_batch_constraints
from workbench.postgres import reject

revision = "0001_workbench"
down_revision = None


def upgrade():
    conn = op.get_bind()
    if set(inspect(conn).get_table_names()).intersection(Base.metadata.tables):
        raise RuntimeError("Baseline requires an empty workbench schema.")
    Base.metadata.create_all(conn)
    _step_batch_constraints(conn)
    reject(conn, "audit_events", "UPDATE OR DELETE", "TRUE", "audit_events is append-only")
