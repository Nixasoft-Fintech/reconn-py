import json
import logging
import tempfile
import uuid

from pathlib import Path
from time import perf_counter
from typing import Any, Literal

from fastapi import (
    APIRouter,
    BackgroundTasks,
    Depends,
    File,
    Form,
    HTTPException,
    UploadFile,
)

from app.adapters.base import AdapterError
from app.adapters.bank_statement_adapter import (
    BankColumnMapping,
    BankMappingError,
    BankStatementAdapter,
    normalize_bank_statement,
)
from app.adapters.combined_report_adapter import CombinedReportAdapter
from app.adapters.fund_request_adapter import FundRequestAdapter
from app.adapters.va_transaction_adapter import VATransactionAdapter

from app.core.dependencies import get_current_user
from app.db_models.user import User
from app.matching.engine import MatchingConfig, reconcile_transactions

from app.services.reconciliation.persistence import (
    build_frontend_summary,
    create_pending_job,
    save_reconciliation_background,
)

from app.utils.file_reader import (
    FileReadError,
    read_bank_statement_file,
    read_tabular_file,
)
from app.utils.file_upload import safe_filename, save_upload

logger = logging.getLogger(__name__)

router = APIRouter()

router = APIRouter()

@router.post("/api/reconcile")
async def reconcile(
    background_tasks: BackgroundTasks,
    current_user: User = Depends(get_current_user),
    bank_statement_file: list[UploadFile] = File(...),
    fund_request_file: UploadFile | None = File(None),
    va_transaction_file: UploadFile | None = File(None),
    organization_report_file: UploadFile | None = File(None),
    transaction_type: Literal["all", "debit", "credit"] = Form("all"),
    bank_mapping: str | None = Form(None),
) -> dict[str, Any]:
    """
    Reconcile Fund Request and VA Transaction reports against
    one or multiple bank statements.

    Automatic bank detection is used when bank_mapping is omitted.
    Manual mapping is retained for a single custom bank statement.
    """
    api_start = perf_counter()

    request_id = str(uuid.uuid4())

    logger.info(
        "[%s] Reconciliation request started | user_id=%s",
        request_id,
        current_user.id,
    )

    if not bank_statement_file:
        raise HTTPException(
            status_code=422,
            detail="Upload at least one bank statement.",
        )

    # Validate organization report upload mode.
    has_fund_request = fund_request_file is not None
    has_va_transaction = va_transaction_file is not None
    has_combined_report = organization_report_file is not None

    upload_mode = "combined" if has_combined_report else "separate"

    logger.info(
        "[%s] Upload mode=%s | bank_files=%d",
        request_id,
        upload_mode,
        len(bank_statement_file),
    )

    # Combined report cannot be mixed with separate reports.
    if has_combined_report and (has_fund_request or has_va_transaction):
        raise HTTPException(
            status_code=422,
            detail=(
                "Upload either one combined organization report "
                "or separate Fund Request and VA Transaction reports, not both."
            ),
        )

    # Separate mode requires both reports.
    if not has_combined_report and not (has_fund_request and has_va_transaction):
        raise HTTPException(
            status_code=422,
            detail=(
                "Upload either one combined organization report "
                "or both Fund Request and VA Transaction reports."
            ),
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
            # Read organization reports.
            fund_transactions = []
            va_transactions = []
            organization_transactions = []

            if organization_report_file is not None:
                # Combined organization report containing all five products.
                logger.info(
                    "[%s] Reading organization report | filename=%s",
                    request_id,
                    organization_report_file.filename,
                )
                organization_path = await save_upload(
                    organization_report_file,
                    folder,
                )

                _, organization_transactions = CombinedReportAdapter().read(
                    str(organization_path)
                )
                logger.info(
                    "[%s] Organization report normalized | total=%d",
                    request_id,
                    len(organization_transactions),
                )

            else:
                # Existing separate Fund Request and VA reports.
                fund_path = await save_upload(fund_request_file, folder)
                va_path = await save_upload(va_transaction_file, folder)

                _, fund_transactions = FundRequestAdapter().read(str(fund_path))
                _, va_transactions = VATransactionAdapter().read(str(va_path))

                logger.info(
                    "[%s] Separate reports normalized | fund_request=%d | va_transaction=%d",
                    request_id,
                    len(fund_transactions),
                    len(va_transactions),
                )

            # Normalize every bank statement separately.
            bank_transactions = []
            bank_files_processed = []

            for bank_file_id, upload in enumerate(bank_statement_file, start=1):
                bank_start = perf_counter()

                logger.info(
                    "[%s] Processing bank file %d/%d | filename=%s",
                    request_id,
                    bank_file_id,
                    len(bank_statement_file),
                    upload.filename,
                )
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

                # Keep both credit and debit transactions for reconciliation.
                bank_transactions.extend(transactions)

                bank_files_processed.append(
                    {
                        "bank_file_id": bank_file_id,
                        "file_name": filename,
                        "bank_name": profile_name,
                        "bank_format": bank_format,
                        "account_number": metadata.get("account_number"),
                        "account_holder": metadata.get("account_holder"),
                        "transaction_count": len(transactions),
                    }
                )
                logger.info(
                    "[%s] Bank file normalized | filename=%s | bank=%s | format=%s | rows=%d | duration=%.2fs",
                    request_id,
                    filename,
                    profile_name,
                    bank_format,
                    len(transactions),
                    perf_counter() - bank_start,
                )

            read_time = perf_counter() - read_start
            logger.info(
                "[%s] File reading and normalization completed | duration=%.2fs | source_rows=%d | bank_rows=%d",
                request_id,
                read_time,
                len(fund_transactions)
                + len(va_transactions)
                + len(organization_transactions),
                len(bank_transactions),
            )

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

        # Combine all uploaded source transactions.
        source_transactions = [
            *fund_transactions,
            *va_transactions,
            *organization_transactions,
        ]

        # Filter source products according to transaction_type.
        transaction_type_sources = {
            "debit": {
                "payout",
                "nxpayout",
                "upi_payout",
            },
            "credit": {
                "fund_request",
                "va_transaction",
            },
        }

        if transaction_type != "all":
            allowed_source_types = transaction_type_sources[transaction_type]

            source_transactions = [
                transaction
                for transaction in source_transactions
                if (transaction.source_type or "").strip().casefold()
                in allowed_source_types
            ]

        if not source_transactions:
            raise HTTPException(
                status_code=422,
                detail=(
                    f"No source transactions available for "
                    f"transaction_type='{transaction_type}'."
                ),
            )

        logger.info(
            "[%s] Transaction type filter applied | type=%s | source_records=%d",
            request_id,
            transaction_type,
            len(source_transactions),
        )

        # Run reconciliation using filtered sources and all bank transactions.
        output = reconcile_transactions(
            source_transactions,
            bank_transactions,
            MatchingConfig(),
        )

        reconcile_time = perf_counter() - reconcile_start
        logger.info(
            "[%s] Matching engine completed | duration=%.2fs",
            request_id,
            reconcile_time,
        )

        # Build frontend summary before scheduling persistence.
        summary_start = perf_counter()

        summary = build_frontend_summary(output)

        summary_time = perf_counter() - summary_start
        logger.info(
            "[%s] Summary generation completed | duration=%.2fs",
            request_id,
            summary_time,
        )
        logger.info(
            "[%s] Creating reconciliation job | bank_files=%d",
            request_id,
            len(bank_files_processed),
        )
        # Create the job before starting background persistence.
        job_id = create_pending_job(
            user_id=current_user.id,
            fund_request_filename=(
                safe_filename(fund_request_file.filename)
                if fund_request_file is not None
                else None
            ),
            va_transaction_filename=(
                safe_filename(va_transaction_file.filename)
                if va_transaction_file is not None
                else None
            ),
            organization_report_filename=(
                safe_filename(organization_report_file.filename)
                if organization_report_file is not None
                else None
            ),
            bank_files=bank_files_processed,
            output=output,
        )
        logger.info(
            "[%s] Reconciliation job created | job_id=%s",
            request_id,
            job_id,
        )
        # Schedule database persistence after returning the response.
        background_tasks.add_task(
            save_reconciliation_background,
            job_id,
            output,
        )
        logger.info(
            "[%s] Database persistence scheduled | job_id=%s",
            request_id,
            job_id,
        )

        # Total endpoint execution time.
        total_time = perf_counter() - api_start

        logger.info(
            "[%s] API processing completed | job_id=%s | duration=%.2fs",
            request_id,
            job_id,
            total_time,
        )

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

