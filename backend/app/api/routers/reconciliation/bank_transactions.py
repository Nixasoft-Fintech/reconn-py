import uuid
from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Path as PathParam, Query
from fastapi.responses import StreamingResponse
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.db_models.user import User
from app.services.reconciliation.query import (
    ResultSearchFilters,
    count_matched_bank_transactions,
    count_unmatched_bank_transactions,
    get_db_session,
    list_matched_bank_transactions,
    list_unmatched_bank_transactions,
    serialize_result,
    serialize_unmatched_bank,
)
from app.services.csv_export_service import (
    bank_matched_csv,
    bank_unmatched_csv,
    build_export_filename,
)
from app.services.bank_transaction_service import (
    delete_unmatched_bank_transaction,
)
from app.services.errors import ServiceError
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
    BankTransactionStatus,
    _csv_download,
    _require_completed_job,
)

router = APIRouter()


@router.get("/api/reconciliation/{job_id}/bank-transactions")
def get_bank_transaction_results(
    job_id: uuid.UUID,
    status: BankTransactionStatus = Query(...),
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
    """Return stored Bank Transaction results for a completed job."""

    job = _require_completed_job(session, job_id, current_user)

    offset = (page - 1) * limit
    filters = ResultSearchFilters(
        reference=reference,
        amount=amount,
        name=name,
        bank=bank,
        bank_row_number=bank_row_number,
        search=search,
    )

    if status == "MATCHED":
        total = count_matched_bank_transactions(
            session,
            job_id,
            filters,
        )
        rows = list_matched_bank_transactions(
            session,
            job_id,
            search=filters,
            offset=offset,
            limit=limit,
        )
        items = [serialize_result(row) for row in rows]
    else:
        total = count_unmatched_bank_transactions(
            session,
            job_id,
            filters,
        )
        rows = list_unmatched_bank_transactions(
            session,
            job_id,
            search=filters,
            offset=offset,
            limit=limit,
        )
        items = [serialize_unmatched_bank(row) for row in rows]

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
        "items": items,
    }


@router.delete("/api/reconciliation/{job_id}/bank-transactions/{bank_transaction_id}")
def delete_bank_transaction_result(
    job_id: uuid.UUID,
    bank_transaction_id: int = PathParam(..., ge=1),
    session: Session = Depends(get_db_session),
) -> dict[str, Any]:
    """Permanently delete one unmatched bank statement row.

    Only the persisted ``UnmatchedBankTransaction`` row is removed. The
    original uploaded bank statement file and every reconciliation result are
    left untouched. Settled or linked rows are rejected.
    """

    try:
        delete_unmatched_bank_transaction(
            session,
            job_id,
            bank_transaction_id,
        )
    except ServiceError as exc:
        raise HTTPException(
            status_code=exc.status_code,
            detail=str(exc),
        ) from exc

    return {
        "job_id": str(job_id),
        "bank_transaction_id": bank_transaction_id,
        "deleted": True,
    }


@router.get("/api/reconciliation/{job_id}/bank-transactions/export")
def export_bank_transaction_results(
    job_id: uuid.UUID,
    status: BankTransactionStatus = Query(...),
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Download every persisted bank transaction result for one status."""

    _require_completed_job(session, job_id, current_user)

    bind = session.get_bind()

    if status == "MATCHED":
        content = bank_matched_csv(bind, job_id)
    else:
        content = bank_unmatched_csv(bind, job_id)

    return _csv_download(
        content,
        build_export_filename("bank_transactions", status, job_id),
    )
