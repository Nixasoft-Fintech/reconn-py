from fastapi import APIRouter

from app.api.routers.health import router as health_router
from app.api.routers.internal import router as internal_router
from app.api.routers.reconciliation import router as reconciliation_router
from app.api.routers.companies import router as companies_router
from app.api.routers.auth import router as auth_router
from app.api.routers.manual_settlements import router as manual_settlements_router

router = APIRouter()

router.include_router(health_router)
router.include_router(internal_router)
router.include_router(reconciliation_router)
router.include_router(companies_router)
router.include_router(auth_router)
router.include_router(manual_settlements_router)