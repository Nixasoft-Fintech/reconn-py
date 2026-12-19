"""restore reconciliation unique indexes

Revision ID: b035a8033023
Revises: 10cacadf713c
Create Date: 2026-12-19 11:06:46.053363

"""

from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa

# revision identifiers, used by Alembic.
revision: str = "b035a8033023"
down_revision: Union[str, Sequence[str], None] = "10cacadf713c"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_index(
        "uq_reconciliation_results_job_source_row",
        "reconciliation_results",
        ["job_id", "source_type", "source_row_number"],
        unique=True,
        postgresql_where=sa.text("source_row_number IS NOT NULL"),
    )

    op.create_index(
        "uq_unmatched_bank_transactions_job_file_row",
        "unmatched_bank_transactions",
        ["job_id", "bank_file_id", "statement_row_number"],
        unique=True,
        postgresql_where=sa.text(
            "bank_file_id IS NOT NULL AND statement_row_number IS NOT NULL"
        ),
    )


def downgrade() -> None:
    op.drop_index(
        "uq_unmatched_bank_transactions_job_file_row",
        table_name="unmatched_bank_transactions",
    )

    op.drop_index(
        "uq_reconciliation_results_job_source_row",
        table_name="reconciliation_results",
    )