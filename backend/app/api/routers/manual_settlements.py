
from __future__ import annotations

import uuid
from typing import Any, Literal

from fastapi import APIRouter, Depends, HTTPException
from sqlalchemy.orm import Session

from app.core.dependencies import get_current_user
from app.db_models.manual_settlement import ManualSettlement
from app.db_models.reconciliation_job import ReconciliationJob
from app.db_models.user import User
from app.schemas.manual_settlement import (
    ManualSettlementCreate,
    ManualSettlementReversal,
)
from app.services.errors import ServiceError
from app.services.manual_settlement_service import (
    create_manual_settlement,
    list_settlements,
    reverse_manual_settlement,
    serialize_settlement,
    serialize_settlement_item,
)
from app.services.reconciliation.query import get_db_session
from app.utils.pagination import DEFAULT_LIMIT, DEFAULT_PAGE, LimitParam, PageParam

router = APIRouter()


def _raise_service_error(exc: ServiceError) -> None:
    """Translate an expected service failure into an HTTP response."""
    raise HTTPException(status_code=exc.status_code, detail=str(exc))


@router.post(
    "/api/reconciliation/{job_id}/manual-settlements",
    status_code=201,
)
def create_manual_settlement_endpoint(
    job_id: uuid.UUID,
    payload: ManualSettlementCreate,
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Settle one source record against one bank row."""

    # Check whether the reconciliation job exists.
    job = session.get(ReconciliationJob, job_id)

    if job is None:
        raise HTTPException(
            status_code=404,
            detail="Reconciliation job not found.",
        )

    # Customers can access only their own jobs.
    # Admins can access any job.
    if current_user.role != "admin" and job.user_id != current_user.id:
        raise HTTPException(
            status_code=404,
            detail="Reconciliation job not found.",
        )

    try:
        settlement = create_manual_settlement(
            session,
            job_id,
            payload,
        )
    except ServiceError as exc:
        _raise_service_error(exc)

    return serialize_settlement(session, settlement)


@router.get("/api/reconciliation/{job_id}/manual-settlements")
def list_settlements_endpoint(
    job_id: uuid.UUID,
    status: Literal["all", "manual", "reversed"] = "all",
    page: PageParam = DEFAULT_PAGE,
    limit: LimitParam = DEFAULT_LIMIT,
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Return automatic, active manual and reversed settlements."""

    # Check job existence and ownership.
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

    try:
        total, items = list_settlements(
            session,
            job_id,
            status=status,
            page=page,
            limit=limit,
        )
    except ServiceError as exc:
        _raise_service_error(exc)

    total_pages = (total + limit - 1) // limit

    return {
        "job_id": str(job_id),
        "status": status,
        "total": total,
        "page": page,
        "limit": limit,
        "total_pages": total_pages,
        "has_next": page < total_pages,
        "has_previous": page > 1,
        "items": [serialize_settlement_item(item) for item in items],
    }


@router.post("/api/reconciliation/manual-settlements/{settlement_id}/reverse")
def reverse_manual_settlement_endpoint(
    settlement_id: uuid.UUID,
    payload: ManualSettlementReversal | None = None,
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Reverse an active manual settlement and restore both records."""

    # Find the settlement.
    settlement_record = session.get(ManualSettlement, settlement_id)

    if settlement_record is None:
        raise HTTPException(
            status_code=404,
            detail="Manual settlement not found.",
        )

    # Find the reconciliation job associated with the settlement.
    job = session.get(ReconciliationJob, settlement_record.job_id)

    if job is None:
        raise HTTPException(
            status_code=404,
            detail="Reconciliation job not found.",
        )

    # Admins can reverse any settlement.
    # Customers can reverse only their own settlements.
    if current_user.role != "admin" and job.user_id != current_user.id:
        raise HTTPException(
            status_code=404,
            detail="Manual settlement not found.",
        )

    reason = payload.reason if payload is not None else None

    try:
        settlement = reverse_manual_settlement(
            session,
            settlement_id,
            reason=reason,
        )
    except ServiceError as exc:
        _raise_service_error(exc)

    return serialize_settlement(session, settlement)
