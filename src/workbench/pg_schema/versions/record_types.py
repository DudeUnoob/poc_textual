from alembic import op

from workbench.migrations import _step_record_types

revision = "0002_record_types"
down_revision = "0001_workbench"


def upgrade():
    # The baseline builds today's tables, so on a new database these columns are already there.
    _step_record_types(op.get_bind())
