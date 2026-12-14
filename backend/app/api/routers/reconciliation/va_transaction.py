import uuid
from typing import Any
import logging
from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.db_models.user import User
from app.services.reconciliation.query import (
    FRONTEND_STATUS_MAP,
    ResultSearchFilters,
    count_va_transaction_results,
    get_db_session,
    list_va_transaction_results,
    serialize_result,
)
from app.services.csv_export_service import (
    build_export_filename,
    va_transaction_csv,
)
from app.utils.search_params import (
    AmountFilterParam,
    BankRowNumberFilterParam,
    TextFilterParam,
)
from app.utils.pagination import (
    DEFAULT_LIMIT,
    DEFAULT_PAGE,
    LimitParam,
    PageParam,
)

from .common import (
    VATransactionStatus,
    _csv_download,
    _require_completed_job,
)

logger = logging.getLogger(__name__)

router = APIRouter()


@router.get("/api/reconciliation/{job_id}/va-transactions")
def get_va_transaction_results(
    job_id: uuid.UUID,
    status: VATransactionStatus = Query(...),
    search: TextFilterParam = None,
    reference: TextFilterParam = None,
    amount: AmountFilterParam = None,
    name: TextFilterParam = None,
    bank: TextFilterParam = None,
    bank_row_number: BankRowNumberFilterParam = None,
    page: PageParam = DEFAULT_PAGE,
    limit: LimitParam = DEFAULT_LIMIT,
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Return stored VA Transaction results for a completed reconciliation job."""

    job = _require_completed_job(session, job_id, current_user)

    internal_status = FRONTEND_STATUS_MAP[status]
    filters = ResultSearchFilters(
        reference=reference,
        amount=amount,
        name=name,
        bank=bank,
        bank_row_number=bank_row_number,
        search=search,
    )

    total = count_va_transaction_results(
        session,
        job_id,
        internal_status,
        filters,
    )

    logger.info(
        "VA API filters | job_id=%s | status=%s | internal_status=%s | filters=%s",
        job_id,
        status,
        internal_status,
        filters,
    )

    offset = (page - 1) * limit

    rows = list_va_transaction_results(
        session,
        job_id,
        internal_status,
        search=filters,
        offset=offset,
        limit=limit,
    )

    total_pages = (total + limit - 1) // limit

    return {
        "job_id": str(job.job_id),
        "status": status,
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": total_pages,
        "has_next": page < total_pages,
        "has_previous": page > 1,
        "items": [serialize_result(row) for row in rows],
    }


@router.get("/api/reconciliation/{job_id}/va-transactions/export")
def export_va_transaction_results(
    job_id: uuid.UUID,
    status: VATransactionStatus = Query(...),
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Download every persisted VA Transaction result for one status."""

    _require_completed_job(session, job_id, current_user)

    return _csv_download(
        va_transaction_csv(
            session.get_bind(),
            job_id,
            FRONTEND_STATUS_MAP[status],
        ),
        build_export_filename("va_transactions", status, job_id),
    )
