import json
import logging
import time
import uuid

from typing import Any

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import StreamingResponse

from app.core.dependencies import get_current_user
from app.database.connection import SessionLocal
from app.db_models.reconciliation_job import ReconciliationJob
from app.db_models.user import User

from app.services.failure_classifier import get_failure_message
from app.services.reconciliation.persistence import (
    build_frontend_summary,
    retry_outputs,
    save_reconciliation,
)
from time import sleep

router = APIRouter()
logger = logging.getLogger(__name__)

@router.post("/api/reconciliation/{job_id}/retry")
def retry_reconciliation_persistence(
    job_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
) -> dict[str, Any]:
    """Retry persistence using the original in-memory reconciliation output."""

    with SessionLocal() as session:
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

        if job.status == "COMPLETED":
            return {
                "job_id": str(job_id),
                "status": "COMPLETED",
                "message": "This reconciliation job is already completed.",
            }

    output = retry_outputs.get(job_id)

    if output is None:
        raise HTTPException(
            status_code=410,
            detail=(
                "Original reconciliation output is no longer available. "
                "The backend may have restarted. Please upload the original "
                "files and run reconciliation again."
            ),
        )

    try:
        save_reconciliation(job_id, output)

        return {
            "job_id": str(job_id),
            "status": "COMPLETED",
            "message": "Reconciliation data persisted successfully.",
            "summary": build_frontend_summary(output),
        }

    except Exception as exc:
        try:
            with SessionLocal.begin() as session:
                job = session.get(ReconciliationJob, job_id)

                if job is not None and job.status != "COMPLETED":
                    job.status = "FAILED"

        except Exception:
            pass

        raise HTTPException(
            status_code=503,
            detail=f"Database persistence retry failed: {str(exc)}",
        ) from exc


@router.get("/api/reconciliation/{job_id}/events")
def reconciliation_status_events(
    job_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
):
    """Stream reconciliation job status changes using Server-Sent Events."""

    with SessionLocal() as session:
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

    def event_stream():
        last_status = None

        while True:
            try:
                with SessionLocal() as session:
                    job = session.get(ReconciliationJob, job_id)

                    if job is None:
                        payload = {
                            "job_id": str(job_id),
                            "status": "NOT_FOUND",
                            "message": "Reconciliation job not found.",
                        }

                        yield ("event: status\n" f"data: {json.dumps(payload)}\n\n")
                        return

                    status = job.status
                    failure_code = job.failure_code
                    completed_at = (
                        job.completed_at.isoformat() if job.completed_at else None
                    )

            except Exception:
                logger.exception(
                    "Failed to retrieve reconciliation status. Job ID: %s",
                    job_id,
                )

                payload = {
                    "job_id": str(job_id),
                    "status": "STATUS_CHECK_ERROR",
                    "message": (
                        "We couldn't retrieve your reconciliation status because "
                        "the database is temporarily unavailable. We'll try again."
                    ),
                }

                yield ("event: status\n" f"data: {json.dumps(payload)}\n\n")

                sleep(2)
                continue

            if status != last_status:
                if status == "COMPLETED":
                    message = (
                        "Reconciliation completed successfully. "
                        "Your results are ready."
                    )
                elif status == "FAILED":
                    message = get_failure_message(failure_code)
                else:
                    message = "Reconciliation is being processed..."

                payload = {
                    "job_id": str(job_id),
                    "status": status,
                    "message": message,
                    "failure_code": (failure_code if status == "FAILED" else None),
                    "completed_at": completed_at,
                }

                yield ("event: status\n" f"data: {json.dumps(payload)}\n\n")

                last_status = status

            if status in {"COMPLETED", "FAILED"}:
                return

            sleep(1)

    return StreamingResponse(
        event_stream(),
        media_type="text/event-stream",
        headers={
            "Cache-Control": "no-cache",
            "Connection": "keep-alive",
            "X-Accel-Buffering": "no",
        },
    )
