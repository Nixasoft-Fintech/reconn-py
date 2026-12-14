from typing import Literal

from fastapi import HTTPException
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.db_models.user import User
from app.services.reconciliation.query import (
    COMPLETED_JOB_STATUS,
    get_reconciliation_job,
)


FundRequestStatus = Literal["MATCHED", "NOT_FOUND"]
FundRequestResultStatus = Literal["MATCHED", "NOT_FOUND", "REJECTED"]
VATransactionStatus = Literal["MATCHED", "NOT_FOUND"]
BankTransactionStatus = Literal["MATCHED", "NOT_FOUND"]

PayoutResultStatus = Literal[
    "MATCHED",
    "NOT_FOUND",
    "REJECTED",
]

PAYOUT_FRONTEND_STATUS_MAP = {
    "MATCHED": "MATCHED",
    "NOT_FOUND": (
        "NOT_FOUND",
        "INVALID_SOURCE_RECORD",
        "MISSING_REFERENCE",
        "AMBIGUOUS",
    ),
    "REJECTED": "EXCLUDED_BY_STATUS",
}

CSV_MEDIA_TYPE = "text/csv; charset=utf-8"


def _require_completed_job(
    session: Session,
    job_id,
    current_user: User,
):
    """Validate job existence, ownership and completion."""

    job = get_reconciliation_job(session, job_id)

    if job is None:
        raise HTTPException(
            status_code=404,
            detail=f"Reconciliation job '{job_id}' was not found.",
        )

    if current_user.role != "admin" and job.user_id != current_user.id:
        raise HTTPException(
            status_code=404,
            detail=f"Reconciliation job '{job_id}' was not found.",
        )

    if (job.status or "").strip().upper() != COMPLETED_JOB_STATUS:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Reconciliation job '{job_id}' is not completed "
                f"(status: {job.status})."
            ),
        )

    return job


def _csv_download(content, filename: str) -> StreamingResponse:
    """Return a streamed CSV attachment with the shared download headers."""

    return StreamingResponse(
        content,
        media_type=CSV_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )