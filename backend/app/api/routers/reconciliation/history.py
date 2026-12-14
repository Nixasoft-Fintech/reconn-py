import uuid

from typing import Any

from fastapi import APIRouter, Depends, HTTPException, Query
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.db_models.reconciliation_job import ReconciliationJob
from app.db_models.reconciliation_summary import ReconciliationSummary
from app.db_models.user import User

from app.services.reconciliation.query import (
    get_db_session,
    get_reconciliation_history_job,
    list_reconciliation_history,
)

from app.utils.pagination import (
    DEFAULT_LIMIT,
    DEFAULT_PAGE,
    LimitParam,
    PageParam,
)

router = APIRouter()

@router.get("/api/reconciliation/history")
def get_reconciliation_history(
    status: str | None = Query(None, max_length=30),
    page: PageParam = DEFAULT_PAGE,
    limit: LimitParam = DEFAULT_LIMIT,
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Return persisted reconciliation jobs, newest first."""

    total, items = list_reconciliation_history(
        session,
        page=page,
        limit=limit,
        status=status,
        user_id=(None if current_user.role == "admin" else current_user.id),
    )

    total_pages = (total + limit - 1) // limit

    return {
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": total_pages,
        "has_next": page < total_pages,
        "has_previous": page > 1,
        "items": items,
    }


@router.get("/api/reconciliation/history/{job_id}")
def get_reconciliation_history_detail(
    job_id: uuid.UUID,
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Return one persisted reconciliation job without rerunning it."""

    job = session.get(ReconciliationJob, job_id)

    if job is None:
        raise HTTPException(
            status_code=404,
            detail="Reconciliation job not found.",
        )

    if current_user.role != "admin" and job.user_id != current_user.id:
        raise HTTPException(
            status_code=404,
            detail="Reconciliation job not found.",
        )

    item = get_reconciliation_history_job(session, job_id)

    if item is None:
        raise HTTPException(
            status_code=404,
            detail="Reconciliation job not found.",
        )

    return item


@router.get("/api/reconciliation/latest/summary")
def get_reconciliation_summary(
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """
    Retrieve the latest saved reconciliation summary
    belonging to the currently authenticated user.
    """

    job = session.scalar(
        select(ReconciliationJob)
        .join(
            ReconciliationSummary,
            ReconciliationSummary.job_id == ReconciliationJob.job_id,
        )
        .where(ReconciliationJob.user_id == current_user.id)
        .order_by(
            ReconciliationJob.created_at.desc(),
            ReconciliationJob.job_id.desc(),
        )
        .limit(1)
    )

    if job is None:
        raise HTTPException(
            status_code=404,
            detail="No reconciliation summary found.",
        )

    summary_record = session.scalar(
        select(ReconciliationSummary).where(ReconciliationSummary.job_id == job.job_id)
    )

    return {
        "job_id": str(job.job_id),
        "status": job.status,
        "created_at": (job.created_at.isoformat() if job.created_at else None),
        "completed_at": (job.completed_at.isoformat() if job.completed_at else None),
        "summary": summary_record.summary_data,
    }
