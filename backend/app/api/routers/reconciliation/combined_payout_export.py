import uuid

from fastapi import APIRouter, Depends, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.db_models.user import User
from app.services.reconciliation.query import get_db_session
from app.services.csv_export_service import (
    all_payouts_csv,
    build_export_filename,
)

from .common import (
    PayoutResultStatus,
    PAYOUT_FRONTEND_STATUS_MAP,
    _csv_download,
    _require_completed_job,
)

router = APIRouter()


@router.get("/api/reconciliation/{job_id}/all-payouts/export")
def export_all_payout_results(
    job_id: uuid.UUID,
    status: PayoutResultStatus = Query(...),
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Download combined Payout, UPI Payout and NXPayout results."""

    _require_completed_job(session, job_id, current_user)

    return _csv_download(
        all_payouts_csv(
            session.get_bind(),
            job_id,
            PAYOUT_FRONTEND_STATUS_MAP[status],
        ),
        build_export_filename("all_payouts", status, job_id),
    )
