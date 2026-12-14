from fastapi import APIRouter

from app.api.routers.reconciliation import router as reconciliation_router

router = APIRouter()

router.include_router(reconciliation_router)