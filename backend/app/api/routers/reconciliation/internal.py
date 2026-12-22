import logging
import os
import secrets
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Depends
from app.db_models.user import User  # Use your actual User model path
from app.core.dependencies import (
    get_current_user,
)  # Use your actual auth dependency path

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


@router.post("/api/admin/cleanup-expired-reconciliations")
def admin_cleanup_expired_reconciliations(
    current_user: User = Depends(get_current_user),
):
    if current_user.role != "admin":
        raise HTTPException(
            status_code=403,
            detail="Admin access required.",
        )

    deleted_count = cleanup_expired_reconciliations()

    if deleted_count == 0:
        return {
            "success": True,
            "deleted_count": 0,
            "message": "No expired reconciliation data found.",
        }

    return {
        "success": True,
        "deleted_count": deleted_count,
        "message": f"Successfully deleted {deleted_count} expired reconciliation jobs.",
    }
