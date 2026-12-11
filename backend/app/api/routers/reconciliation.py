import json
import tempfile
from pathlib import Path
from time import perf_counter, sleep
from fastapi.responses import StreamingResponse
from typing import Any
import uuid
from sqlalchemy import select
from app.db_models.reconciliation_summary import ReconciliationSummary
from app.services.reconciliation.query import (
    COMPLETED_JOB_STATUS,
    FRONTEND_STATUS_MAP,
    ResultSearchFilters,
    count_fund_request_results,
    get_db_session,
    get_reconciliation_job,
    list_fund_request_results,
    list_reconciliation_history,
    get_reconciliation_history_job,
    serialize_result,
    count_va_transaction_results,
    list_va_transaction_results,
    count_matched_bank_transactions,
    count_unmatched_bank_transactions,
    list_matched_bank_transactions,
    list_unmatched_bank_transactions,
    serialize_unmatched_bank,
)
from app.utils.search_params import (
    AmountFilterParam,
    BankRowNumberFilterParam,
    TextFilterParam,
)
from sqlalchemy.orm import Session

from app.utils.pagination import DEFAULT_LIMIT, DEFAULT_PAGE, LimitParam, PageParam

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
    Path as PathParam,
    Query
)

from app.adapters.base import AdapterError
from app.adapters.bank_statement_adapter import (
    BankColumnMapping,
    BankMappingError,
    BankStatementAdapter,
    normalize_bank_statement,
)
from app.adapters.fund_request_adapter import FundRequestAdapter
from app.adapters.va_transaction_adapter import VATransactionAdapter

from app.utils.file_reader import (
    FileReadError,
    read_tabular_file,
    read_bank_statement_file,
)
from app.core.dependencies import get_current_user
from app.db_models.user import User

from app.matching.engine import MatchingConfig, reconcile_transactions

from app.services.reconciliation.persistence import (
    create_pending_job,
    save_reconciliation_background,
    build_frontend_summary,
    _bank_debit_credit,
    retry_outputs,
    save_reconciliation,
)
import logging

from app.database.connection import SessionLocal
from app.db_models.reconciliation_job import ReconciliationJob
from app.services.csv_export_service import (
    bank_matched_csv,
    bank_unmatched_csv,
    build_export_filename,
    fund_request_csv,
    va_transaction_csv,
)
from app.services.failure_classifier import get_failure_message
from app.utils.file_upload import safe_filename, save_upload
from typing import Any, Literal
from app.services.bank_transaction_service import (
    delete_unmatched_bank_transaction,
)
from app.services.errors import ServiceError

logger = logging.getLogger(__name__)

router = APIRouter()

def _raise_service_error(exc: ServiceError) -> None:
    """Translate an expected service failure into an HTTP response."""
    raise HTTPException(status_code=exc.status_code, detail=str(exc))

FundRequestStatus = Literal["MATCHED", "NOT_FOUND"]
FundRequestResultStatus = Literal["MATCHED", "NOT_FOUND", "REJECTED"]
VATransactionStatus = Literal["MATCHED", "NOT_FOUND"]
BankTransactionStatus = Literal["MATCHED", "NOT_FOUND"]
CSV_MEDIA_TYPE = "text/csv; charset=utf-8"


@router.get("/api/reconciliation/{job_id}/fund-requests")
def get_fund_request_results(
    job_id: uuid.UUID,
    status: FundRequestResultStatus = Query(...),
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
    """Return stored Fund Request results for a completed reconciliation job."""

    job = get_reconciliation_job(session, job_id)

    if job is None:
        raise HTTPException(
            status_code=404,
            detail=f"Reconciliation job '{job_id}' was not found.",
        )

    # Admins can access all jobs; customers can access only their own.
    if current_user.role != "admin" and job.user_id != current_user.id:
        raise HTTPException(
            status_code=404,
            detail=f"Reconciliation job '{job_id}' was not found.",
        )

    if (job.status or "").strip().upper() != COMPLETED_JOB_STATUS:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Reconciliation job '{job_id}' is not completed "
                f"(status: {job.status})."
            ),
        )

    internal_status = FRONTEND_STATUS_MAP[status]
    filters = ResultSearchFilters(
        reference=reference,
        amount=amount,
        name=name,
        bank=bank,
        bank_row_number=bank_row_number,
        search=search,
    )
    total = count_fund_request_results(
        session,
        job_id,
        internal_status,
        filters,
    )

    offset = (page - 1) * limit

    rows = list_fund_request_results(
        session,
        job_id,
        internal_status,
        search=filters,
        offset=offset,
        limit=limit,
    )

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
        "items": [serialize_result(row) for row in rows],
    }


@router.get("/api/reconciliation/{job_id}/va-transactions")
def get_va_transaction_results(
    job_id: uuid.UUID,
    status: VATransactionStatus = Query(...),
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
    """Return stored VA Transaction results for a completed reconciliation job."""

    job = get_reconciliation_job(session, job_id)

    if job is None:
        raise HTTPException(
            status_code=404,
            detail=f"Reconciliation job '{job_id}' was not found.",
        )

    # Admins can access all jobs; customers can access only their own.
    if current_user.role != "admin" and job.user_id != current_user.id:
        raise HTTPException(
            status_code=404,
            detail=f"Reconciliation job '{job_id}' was not found.",
        )

    if (job.status or "").strip().upper() != COMPLETED_JOB_STATUS:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Reconciliation job '{job_id}' is not completed "
                f"(status: {job.status})."
            ),
        )

    internal_status = FRONTEND_STATUS_MAP[status]
    filters = ResultSearchFilters(
        reference=reference,
        amount=amount,
        name=name,
        bank=bank,
        bank_row_number=bank_row_number,
        search=search,
    )

    total = count_va_transaction_results(
        session,
        job_id,
        internal_status,
        filters,
    )

    offset = (page - 1) * limit

    rows = list_va_transaction_results(
        session,
        job_id,
        internal_status,
        search=filters,
        offset=offset,
        limit=limit,
    )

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
        "items": [serialize_result(row) for row in rows],
    }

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

    job = get_reconciliation_job(session, job_id)

    if job is None:
        raise HTTPException(
            status_code=404,
            detail=f"Reconciliation job '{job_id}' was not found.",
        )

    # Admins can access all jobs; customers can access only their own.
    if current_user.role != "admin" and job.user_id != current_user.id:
        raise HTTPException(
            status_code=404,
            detail=f"Reconciliation job '{job_id}' was not found.",
        )

    if (job.status or "").strip().upper() != COMPLETED_JOB_STATUS:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Reconciliation job '{job_id}' is not completed "
                f"(status: {job.status})."
            ),
        )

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

@router.delete(
    "/api/reconciliation/{job_id}/bank-transactions/{bank_transaction_id}"
)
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
        _raise_service_error(exc)

    return {
        "job_id": str(job_id),
        "bank_transaction_id": bank_transaction_id,
        "deleted": True,
    }


def _require_completed_job(
    session: Session,
    job_id: uuid.UUID,
    current_user: User,
):
    """Validate job existence, ownership and completion."""

    job = get_reconciliation_job(session, job_id)

    if job is None:
        raise HTTPException(
            status_code=404,
            detail=f"Reconciliation job '{job_id}' was not found.",
        )

    if current_user.role != "admin" and job.user_id != current_user.id:
        raise HTTPException(
            status_code=404,
            detail=f"Reconciliation job '{job_id}' was not found.",
        )

    if (job.status or "").strip().upper() != COMPLETED_JOB_STATUS:
        raise HTTPException(
            status_code=409,
            detail=(
                f"Reconciliation job '{job_id}' is not completed "
                f"(status: {job.status})."
            ),
        )

    return job


def _csv_download(content, filename: str) -> StreamingResponse:
    """Return a streamed CSV attachment with the shared download headers."""

    return StreamingResponse(
        content,
        media_type=CSV_MEDIA_TYPE,
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
        },
    )


@router.get("/api/reconciliation/{job_id}/fund-requests/export")
def export_fund_request_results(
    job_id: uuid.UUID,
    status: FundRequestStatus = Query(...),
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Download every persisted Fund Request result for one status."""

    _require_completed_job(session, job_id, current_user)

    return _csv_download(
        fund_request_csv(
            session.get_bind(),
            job_id,
            FRONTEND_STATUS_MAP[status],
        ),
        build_export_filename("fund_requests", status, job_id),
    )


@router.get("/api/reconciliation/{job_id}/va-transactions/export")
def export_va_transaction_results(
    job_id: uuid.UUID,
    status: VATransactionStatus = Query(...),
    session: Session = Depends(get_db_session),
    current_user: User = Depends(get_current_user),
) -> StreamingResponse:
    """Download every persisted VA Transaction result for one status."""

    _require_completed_job(session, job_id, current_user)

    return _csv_download(
        va_transaction_csv(
            session.get_bind(),
            job_id,
            FRONTEND_STATUS_MAP[status],
        ),
        build_export_filename("va_transactions", status, job_id),
    )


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

@router.post("/api/reconcile")
async def reconcile(
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    bank_statement_file: list[UploadFile] = File(...),
    fund_request_file: UploadFile = File(...),
    va_transaction_file: UploadFile = File(...),
    bank_mapping: str | None = Form(None),
) -> dict[str, Any]:
    """
    Reconcile Fund Request and VA Transaction reports against
    one or multiple bank statements.

    Automatic bank detection is used when bank_mapping is omitted.
    Manual mapping is retained for a single custom bank statement.
    """
    api_start = perf_counter()

    if not bank_statement_file:
        raise HTTPException(
            status_code=422,
            detail="Upload at least one bank statement.",
        )

    if len(bank_statement_file) > 10:
        raise HTTPException(
            status_code=422,
            detail="A maximum of 10 bank statements can be uploaded at once.",
        )

    # Manual mapping is supported for one custom statement only.
    mapping = None

    if bank_mapping and bank_mapping.strip():
        if len(bank_statement_file) != 1:
            raise HTTPException(
                status_code=422,
                detail=(
                    "Manual bank_mapping supports only one bank statement. "
                    "For multiple statements, leave bank_mapping empty "
                    "and use automatic bank detection."
                ),
            )

        try:
            mapping_payload = json.loads(bank_mapping)

            if not isinstance(mapping_payload, dict):
                raise BankMappingError("bank_mapping must be a JSON object.")

            mapping = BankColumnMapping.from_dict(mapping_payload)

        except (
            json.JSONDecodeError,
            BankMappingError,
            TypeError,
        ) as exc:
            raise HTTPException(
                status_code=422,
                detail=f"Invalid bank mapping: {exc}",
            ) from exc

    with tempfile.TemporaryDirectory(prefix="bank-recon-run-") as temp_dir:

        folder = Path(temp_dir)

        try:
            read_start = perf_counter()
            # Read source reports.
            fund_path = await save_upload(fund_request_file, folder)

            va_path = await save_upload(va_transaction_file, folder)

            _, fund_transactions = FundRequestAdapter().read(str(fund_path))

            _, va_transactions = VATransactionAdapter().read(str(va_path))

            # Normalize every bank statement separately.
            bank_transactions = []
            bank_files_processed = []

            for bank_file_id, upload in enumerate(bank_statement_file, start=1):
                bank_path = await save_upload(upload, folder)

                filename = safe_filename(upload.filename)

                if mapping is not None:
                    # Manual mapping for one custom statement.
                    bank_frame = read_tabular_file(bank_path)

                    adapter = BankStatementAdapter(
                        mapping,
                        bank_name="Manual mapping",
                        bank_format="Manual",
                        source_filename=filename,
                    )

                    transactions = adapter.normalize(bank_frame)

                    profile_name = "Manual mapping"
                    bank_format = "Manual"
                    metadata = {}

                else:
                    # Automatic bank detection.
                    read_result = read_bank_statement_file(bank_path)

                    profile, transactions = normalize_bank_statement(read_result)

                    profile_name = profile.bank_name
                    bank_format = profile.bank_format
                    metadata = read_result.metadata

                # Always preserve the original uploaded filename.
                # Always preserve the original uploaded filename and file ID.
                for transaction in transactions:
                    transaction.source_filename = filename
                    transaction.bank_file_id = bank_file_id

                # Keep only credit transactions for reconciliation.
                credit_transactions = [
                    transaction
                    for transaction in transactions
                    if _bank_debit_credit(transaction)[1] is not None
                ]

                bank_transactions.extend(credit_transactions)

                bank_files_processed.append(
                    {
                        "bank_file_id": bank_file_id,
                        "file_name": filename,
                        "bank_name": profile_name,
                        "bank_format": bank_format,
                        "account_number": metadata.get("account_number"),
                        "account_holder": metadata.get("account_holder"),
                        "transaction_count": len(credit_transactions),
                    }
                )

            read_time = perf_counter() - read_start
            print(f"[PERF] File upload + reading + normalization: {read_time:.2f}s")

        except (
            FileReadError,
            AdapterError,
            BankMappingError,
            ValueError,
        ) as exc:
            raise HTTPException(
                status_code=422,
                detail=str(exc),
            ) from exc

        reconcile_start = perf_counter()
        # Run reconciliation once using all bank transactions.
        output = reconcile_transactions(
            [
                *fund_transactions,
                *va_transactions,
            ],
            bank_transactions,
            MatchingConfig(),
        )

        reconcile_time = perf_counter() - reconcile_start
        print(f"[PERF] Matching engine: {reconcile_time:.2f}s")

        # Build frontend summary before scheduling persistence.
        summary_start = perf_counter()

        summary = build_frontend_summary(output)

        summary_time = perf_counter() - summary_start
        print(f"[PERF] Summary generation: {summary_time:.2f}s")

        # Create the job before starting background persistence.
        job_id = create_pending_job(
            user_id=current_user.id,
            fund_request_filename=safe_filename(fund_request_file.filename),
            va_transaction_filename=safe_filename(va_transaction_file.filename),
            bank_files=bank_files_processed,
            output=output,
        )
        # Schedule database persistence after returning the response.
        background_tasks.add_task(
            save_reconciliation_background,
            job_id,
            output,
        )

        print("[PERF] Database persistence: scheduled in background")

        # Total endpoint execution time.
        total_time = perf_counter() - api_start

        print(f"[PERF] Total API execution: {total_time:.2f}s")

        return {
            "job_id": str(job_id),
            "status": "PENDING",
            "summary": summary,
            "bank_files_processed": bank_files_processed,
            "notice": (
                "All uploaded bank statements were normalized separately "
                "and combined for reconciliation. Automatic bank detection "
                "was used unless manual mapping was supplied. Review "
                "unmatched transactions, duplicates and exceptions."
            ),
        }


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
