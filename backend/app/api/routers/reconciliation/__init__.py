from fastapi import APIRouter

from .auth import router as auth_router
from .bank_transactions import router as bank_transactions_router
from .companies import router as companies_router
from .fund_request import router as fund_request_router
from .health import router as health_router
from .history import router as history_router
from .internal import router as internal_router
from .job_status import router as job_status_router
from .manual_settlements import router as manual_settlements_router
from .nxpayout import router as nxpayout_router
from .payout import router as payout_router
from .reconcile import router as reconcile_router
from .upi_payout import router as upi_payout_router
from .va_transaction import router as va_transaction_router
from .combined_payout_export import router as combined_payout_report

router = APIRouter()

router.include_router(auth_router)
router.include_router(bank_transactions_router)
router.include_router(companies_router)
router.include_router(fund_request_router)
router.include_router(health_router)
router.include_router(history_router)
router.include_router(internal_router)
router.include_router(job_status_router)
router.include_router(manual_settlements_router)
router.include_router(nxpayout_router)
router.include_router(payout_router)
router.include_router(reconcile_router)
router.include_router(upi_payout_router)
router.include_router(va_transaction_router)
router.include_router(combined_payout_report)
