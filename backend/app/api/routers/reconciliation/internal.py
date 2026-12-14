import logging
import os
import secrets
from typing import Any

from fastapi import APIRouter, Header, HTTPException

from app.services.reconciliation.cleanup import (
    cleanup_expired_reconciliations,
)

router = APIRouter()
logger = logging.getLogger(__name__)


@router.post("/api/internal/cleanup-expired-reconciliations")
def trigger_cleanup(
    x_cleanup_secret: str | None = Header(default=None),
) -> dict[str, Any]:
    expected_secret = os.getenv("CLEANUP_SECRET")

    if not expected_secret:
        raise HTTPException(
            status_code=500,
            detail="Cleanup secret is not configured.",
        )

    if not x_cleanup_secret or not secrets.compare_digest(
        x_cleanup_secret,
        expected_secret,
    ):
        raise HTTPException(
            status_code=401,
            detail="Unauthorized.",
        )

    cleanup_expired_reconciliations()

    logger.info("Scheduled reconciliation cleanup triggered successfully.")

    return {
        "success": True,
        "message": "Expired reconciliation cleanup completed.",
    }