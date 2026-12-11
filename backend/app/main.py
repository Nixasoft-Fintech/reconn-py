
from __future__ import annotations

import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from app.api.router import router as api_router
from app.database.connection import SessionLocal
from app.db_models.reconciliation_job import ReconciliationJob


APP_TITLE = "Bank Statement Reconciliation API"

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    try:
        with SessionLocal.begin() as session:
            interrupted_jobs = (
                session.query(ReconciliationJob)
                .filter(ReconciliationJob.status.in_(["PROCESSING", "SAVING"]))
                .all()
            )

            for job in interrupted_jobs:
                job.status = "FAILED"
                job.failure_code = "SERVER_RESTARTED"
                job.failure_message = "Job interrupted because the server restarted."

    except Exception as exc:
        logger.error(f"[LIFESPAN] Recovery failed: {exc!r}")
        raise

    yield


app = FastAPI(title=APP_TITLE, version="0.1.0", lifespan=lifespan)

app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "https://reconn-dashboard.vercel.app",
    ],
    allow_credentials=True,
    allow_methods=["GET", "POST", "PUT", "PATCH", "DELETE"],
    allow_headers=["*"],
)

app.include_router(api_router)
