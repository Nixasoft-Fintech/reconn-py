import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal
from app.db_models.company import Company

from app.database.connection import SessionLocal
from app.db_models.reconciliation_job import ReconciliationJob
from app.db_models.reconciliation_result import ReconciliationResult
from app.db_models.unmatched_bank import UnmatchedBankTransaction
from app.db_models.manual_settlement import (
    ManualSettlement,
    ManualSettlementTarget,
)

from tests.conftest import TEST_USER_ID


def test_cleanup_related_records():
    test_job_id = uuid.uuid4()
    now = datetime.now(timezone.utc)

    with SessionLocal.begin() as session:
        job = ReconciliationJob(
            job_id=test_job_id,
            user_id=TEST_USER_ID,
            status="COMPLETED",
            fund_request_filename="test_fund.xlsx",
            va_transaction_filename="test_va.xlsx",
            bank_files=[],
            created_at=now - timedelta(days=35),
            expires_at=now - timedelta(days=1),
        )

        session.add(job)
        session.flush()

        result = ReconciliationResult(
            job_id=test_job_id,
            source_type="TEST",
            reference_status="MATCHED",
            amount_status="MATCHED",
            user_status="MATCHED",
            date_status="MATCHED",
            final_status="MATCHED",
        )
        session.add(result)

        unmatched_transaction = UnmatchedBankTransaction(
            job_id=test_job_id,
            bank_name="TEST BANK",
            statement_row_number=1,
            utr="TEST-UTR-001",
            amount=Decimal("500.00"),
            direction="CREDIT",
            raw_data={"test": True},
        )
        session.add(unmatched_transaction)

        test_company_id = uuid.uuid4()

        test_company = Company(
            id=test_company_id,
            name="Cleanup Test Company",
            name_key="cleanup test company",
        )

        session.add(test_company)
        session.flush()

        settlement = ManualSettlement(
            job_id=test_job_id,
            company_id=test_company_id,
            status="ACTIVE",
            primary_transaction_type="FUND_REQUEST",
            primary_record_key="TEST-FUND-001",
            counterpart_transaction_type="BANK",
            counterpart_record_key="TEST-BANK-001",
            settlement_remarks="Test settlement for cleanup",
            settled_at=now,
        )
        session.add(settlement)
        session.flush()

        settlement_target = ManualSettlementTarget(
            settlement_id=settlement.id,
            job_id=test_job_id,
            role="PRIMARY",
            transaction_type="FUND_REQUEST",
            record_type="TEST",
            record_id="TEST-RECORD-001",
            record_key="TEST-RECORD-001",
        )
        session.add(settlement_target)

    print("Test job:", test_job_id)
