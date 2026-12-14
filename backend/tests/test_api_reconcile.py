from pathlib import Path
from types import SimpleNamespace
from uuid import UUID

import pytest
from fastapi.testclient import TestClient

from app.main import app
from app.core.dependencies import get_current_user

client = TestClient(app)


# ---------------------------------------------------------
# Authentication override
# ---------------------------------------------------------


@pytest.fixture(autouse=True)
def override_authentication():
    def override_get_current_user():
        return SimpleNamespace(
            id=UUID("00000000-0000-4000-8000-000000000001"),
            role="admin",
        )

    app.dependency_overrides[get_current_user] = override_get_current_user

    yield

    app.dependency_overrides.pop(get_current_user, None)


# ---------------------------------------------------------
# Existing Fund Request + VA test data
# ---------------------------------------------------------

FUND_CSV = (
    "ID,Date Time,User,Amount,Ref No,Status\n"
    "F1,10-11-2026 10:00:00,ACME,100.00,631418480656,approved\n"
)

VA_CSV = (
    "ID,Date Time,User,Txn ID,UTR,VA No,Amount,Status\n"
    "V1,10-11-2026 10:00:00,ACME,T1,631418480657,VA01,200.00,success\n"
)

BANK_CSV = (
    "UTR,Reference,Amount,Customer,Date\n"
    "631418480657,,200.00,ACME,10-11-2026 10:02:00\n"
    "631418480656,,100.00,ACME,10-11-2026 10:03:00\n"
)


# ---------------------------------------------------------
# Actual integration test files
# ---------------------------------------------------------

# Put your three uploaded test files inside:
# tests/test_data/
#
# tests/
#   test_reconciliation_api.py
#   test_data/
#       all_reports_1796966227(5).csv
#       Statements_Report_Fri Dec 11 2026 10_48_26 GMT+0530 (India Standard Time)(5).csv
#       NEXASOF98_KISHAN_11122026091346(5).xlsx

# ---------------------------------------------------------
# Automatically discover integration test files
# ---------------------------------------------------------

TEST_DATA_DIR = Path(__file__).resolve().parent.parent / "uploads"


def find_test_file(pattern: str) -> Path:
    matches = list(TEST_DATA_DIR.glob(pattern))

    if not matches:
        raise FileNotFoundError(
            f"No file found for pattern '{pattern}' in {TEST_DATA_DIR}"
        )

    if len(matches) > 1:
        raise RuntimeError(
            f"Multiple files found for '{pattern}': "
            f"{[file.name for file in matches]}"
        )

    return matches[0]


ORGANIZATION_REPORT_PATH = find_test_file("all_reports_*.csv")

CUB_STATEMENT_PATH = find_test_file("Statements_Report_*.csv")

NEXASOFT_STATEMENT_PATH = find_test_file("NEXASOF98_KISHAN_*.xlsx")

# ---------------------------------------------------------
# Existing separate-report endpoint test
# ---------------------------------------------------------


def test_reconcile_endpoint_returns_fund_request_and_va_results():
    response = client.post(
        "/api/reconcile",
        files=[
            (
                "fund_request_file",
                ("fund.csv", FUND_CSV, "text/csv"),
            ),
            (
                "va_transaction_file",
                ("va.csv", VA_CSV, "text/csv"),
            ),
            (
                "bank_statement_file",
                ("bank.csv", BANK_CSV, "text/csv"),
            ),
        ],
        data={
            "bank_mapping": (
                '{"utr":"UTR","reference_number":"Reference",'
                '"amount":"Amount","user":"Customer","transaction_date":"Date"}'
            )
        },
    )

    assert response.status_code == 200, response.text

    payload = response.json()

    print("\nAPI RESPONSE:", payload)

    assert payload["summary"]["overall"]["total_source_records"] == 2
    assert payload["summary"]["overall"]["total_matched_records"] == 2

    assert "job_id" in payload
    UUID(payload["job_id"])

    assert payload["status"] == "PENDING"
    assert "summary" in payload
    assert "bank_files_processed" in payload
    assert "notice" in payload


# ---------------------------------------------------------
# Existing bank mapping validation test
# ---------------------------------------------------------


def test_reconcile_endpoint_requires_valid_bank_mapping():
    response = client.post(
        "/api/reconcile",
        files=[
            (
                "fund_request_file",
                ("fund.csv", FUND_CSV, "text/csv"),
            ),
            (
                "va_transaction_file",
                ("va.csv", VA_CSV, "text/csv"),
            ),
            (
                "bank_statement_file",
                ("bank.csv", BANK_CSV, "text/csv"),
            ),
        ],
        data={"bank_mapping": '{"narration":"Narration"}'},
    )

    assert response.status_code == 422
    assert "reference field" in response.json()["detail"]


# ---------------------------------------------------------
# New combined-report + multiple-bank integration test
# ---------------------------------------------------------


def test_reconcile_combined_report_with_cub_and_nexasoft():
    required_files = [
        ORGANIZATION_REPORT_PATH,
        CUB_STATEMENT_PATH,
        NEXASOFT_STATEMENT_PATH,
    ]

    for file_path in required_files:
        assert file_path.is_file(), f"Test file not found: {file_path}"

    with (
        ORGANIZATION_REPORT_PATH.open("rb") as organization_file,
        CUB_STATEMENT_PATH.open("rb") as cub_file,
        NEXASOFT_STATEMENT_PATH.open("rb") as nexasoft_file,
    ):
        response = client.post(
            "/api/reconcile",
            files=[
                (
                    "organization_report_file",
                    (
                        ORGANIZATION_REPORT_PATH.name,
                        organization_file,
                        "text/csv",
                    ),
                ),
                (
                    "bank_statement_file",
                    (
                        CUB_STATEMENT_PATH.name,
                        cub_file,
                        "text/csv",
                    ),
                ),
                (
                    "bank_statement_file",
                    (
                        NEXASOFT_STATEMENT_PATH.name,
                        nexasoft_file,
                        "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                    ),
                ),
            ],
        )

    assert response.status_code == 200, response.text

    payload = response.json()

    print("\nCOMBINED RECONCILIATION RESPONSE:")
    print(payload)

    assert payload["status"] == "PENDING"

    assert "job_id" in payload
    UUID(payload["job_id"])

    assert "summary" in payload
    assert "overall" in payload["summary"]

    assert "bank_files_processed" in payload

    processed_banks = payload["bank_files_processed"]

    assert len(processed_banks) == 2

    detected_bank_formats = {
        (item["bank_name"], item["bank_format"]) for item in processed_banks
    }

    print("\nDETECTED BANKS:", detected_bank_formats)

    assert all(item["transaction_count"] > 0 for item in processed_banks)

    # Verify all five organization product types appear
    # in the response summary.
    summary = payload["summary"]

    for source_type in (
        "fund_request",
        "va_transaction",
        "payout",
        "nxpayout",
        "upi_payout",
    ):
        assert source_type in summary, f"Missing summary for {source_type}"

    print("\nOVERALL SUMMARY:", summary["overall"])
