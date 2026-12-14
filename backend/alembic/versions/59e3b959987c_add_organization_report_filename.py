"""add organization report filename

Revision ID: 59e3b959987c
Revises: f3840606a222
Create Date: 2026-12-12 11:58:59.021768

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa


# revision identifiers, used by Alembic.
revision: str = '59e3b959987c'
down_revision: Union[str, Sequence[str], None] = 'f3840606a222'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "reconciliation_jobs",
        sa.Column(
            "organization_report_filename",
            sa.String(length=255),
            nullable=True,
        ),
    )


def downgrade() -> None:
    op.drop_column(
        "reconciliation_jobs",
        "organization_report_filename",
    )