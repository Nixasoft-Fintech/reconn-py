from datetime import datetime
from decimal import Decimal

import pytest

from app.matching.engine import reconcile_transactions, names_match
from app.models.bank_transaction import BankTransaction
from app.models.transaction import SourceTransaction

PAYOUT_SOURCE_TYPES = ["payout", "nxpayout", "upi_payout"]


def source(
    *,
    source_type="fund_request",
    txn_id="SRC-1",
    amount="500.00",
    user="ACME FINTECH",
    status="success",
    utr=None,
    reference_number=None,
    transaction_direction="credit",
):
    raw_data = {}

    if transaction_direction is not None:
        raw_data["_transaction_direction"] = transaction_direction

    return SourceTransaction(
        source_type=source_type,
        source_transaction_id=txn_id,
        utr=utr,
        reference_number=reference_number,
        amount=Decimal(amount) if amount is not None else None,
        user=user,
        transaction_date=datetime.fromisoformat("2026-11-10 10:00:00"),
        status=status,
        raw_data=raw_data,
    )


def bank(
    *,
    row=2,
    amount="500.00",
    user="ACME FINTECH",
    direction="CREDIT",
    utr=None,
    reference_number=None,
    bank_format=None,
    raw_data=None,
    signed_amount=None,
    extracted_references=None,
):
    parsed_amount = Decimal(amount) if amount is not None else None

    if signed_amount is None:
        parsed_signed_amount = parsed_amount
    else:
        parsed_signed_amount = Decimal(signed_amount)

    return BankTransaction(
        bank_row_number=row,
        utr=utr,
        reference_number=reference_number,
        amount=parsed_amount,
        user=user,
        transaction_date=datetime.fromisoformat("2026-11-10 10:05:00"),
        direction=direction,
        signed_amount=parsed_signed_amount,
        bank_format=bank_format,
        raw_data=raw_data or {},
        extracted_references=extracted_references or [],
    )


def payout_source(
    *,
    source_type="payout",
    txn_id="PAYOUT-1",
    amount="500.00",
    utr="UTR123456789",
    status="success",
    direction="debit",
    reference_number=None,
):
    return source(
        source_type=source_type,
        txn_id=txn_id,
        amount=amount,
        status=status,
        utr=utr,
        reference_number=reference_number,
        transaction_direction=direction,
    )


def cub_bank(
    *,
    row=2,
    utr="UTR123456789",
    amount="500.00",
    direction="DEBIT",
    reference_number=None,
):
    return bank(
        row=row,
        utr=utr,
        amount=amount,
        direction=direction,
        signed_amount="-500.00" if direction == "DEBIT" else "500.00",
        bank_format="cub",
        reference_number=reference_number,
    )


def nexasoft_bank(
    *,
    row=2,
    utr="UTR123456789",
    amount="500.00",
    status="PROCESSED",
    direction=None,
):
    return bank(
        row=row,
        utr=utr,
        amount=amount,
        direction=direction,
        signed_amount=amount,
        bank_format="nexasoft",
        raw_data={"Transaction Status": status},
    )


# ---------------------------------------------------------
# Name matching
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "source_name, bank_name",
    [
        ("PAYSWITCH", "PAYSWITCH"),
        ("PAYSWITCH", "PAYWSITCH"),
        ("PAYSWITCH", "AYSWITCH"),
        ("PAYSWITCH", "PAYSWITCH INDIA"),
        ("PAY SWITCH", "PAYSWITCH"),
        ("PAYSWITCH", "PAYSWITCH INDIA PVT LTD"),
        ("PAYSWITCH", "INDIA PAYSWITCH PVT LTD"),
        ("PAYSWITCH", "PAYSWITCH PRIVATE LIMITED"),
        ("PAYSWITCH INDIA", "INDIA PAYSWITCH PVT LTD"),
        ("ACME FINTECH", "FINTECH ACME"),
    ],
)
def test_flexible_party_name_matching(source_name, bank_name):
    assert names_match(source_name, bank_name)


@pytest.mark.parametrize(
    "source_name, bank_name",
    [
        ("PAYSWITCH", "DROPBOTIX"),
        ("ACME", "XYZ TECHNOLOGIES"),
        ("PAYSWITCH", ""),
        ("", "PAYSWITCH"),
        (None, "PAYSWITCH"),
        ("PAYSWITCH", None),
    ],
)
def test_unrelated_or_missing_names_do_not_match(source_name, bank_name):
    assert not names_match(source_name, bank_name)


# ---------------------------------------------------------
# Existing Fund Request matching
# ---------------------------------------------------------


def test_exact_amount_and_name_match():
    result = reconcile_transactions(
        [source(amount="1000.00", user="PAYSWITCH")],
        [bank(amount="1000.00", user="PAY SWITCH")],
    )

    assert len(result.results) == 1
    assert result.results[0].final_status == "MATCHED"
    assert result.results[0].bank is not None
    assert result.results[0].amount_status == "MATCH"
    assert result.results[0].user_status == "MATCH"


def test_wrong_amount_does_not_match():
    result = reconcile_transactions(
        [source(amount="1000.00", user="PAYSWITCH")],
        [bank(amount="900.00", user="PAYSWITCH")],
    )

    assert result.results[0].final_status == "NOT_FOUND"
    assert result.results[0].bank is None


def test_wrong_party_name_does_not_match():
    result = reconcile_transactions(
        [source(amount="1000.00", user="PAYSWITCH")],
        [bank(amount="1000.00", user="DROPBOTIX")],
    )

    assert result.results[0].final_status == "NOT_FOUND"
    assert result.results[0].bank is None


def test_both_amount_and_name_must_match():
    result = reconcile_transactions(
        [source(amount="1000.00", user="PAYSWITCH")],
        [bank(amount="900.00", user="DROPBOTIX")],
    )

    assert result.results[0].final_status == "NOT_FOUND"


# ---------------------------------------------------------
# Existing bank credit / debit handling
# ---------------------------------------------------------


def test_bank_debit_is_not_eligible_for_fund_request():
    result = reconcile_transactions(
        [source(amount="1000.00", user="PAYSWITCH")],
        [
            bank(
                amount="1000.00",
                user="PAYSWITCH",
                direction="DEBIT",
            )
        ],
    )

    assert result.results[0].final_status == "NOT_FOUND"
    assert result.results[0].bank is None
    assert result.summary["unmatched_bank_count"] == 1


def test_bank_credit_is_eligible_for_fund_request():
    result = reconcile_transactions(
        [source(amount="1000.00", user="PAYSWITCH")],
        [
            bank(
                amount="1000.00",
                user="PAYSWITCH",
                direction="CREDIT",
            )
        ],
    )

    assert result.results[0].final_status == "MATCHED"


# ---------------------------------------------------------
# Existing sequential allocation
# ---------------------------------------------------------


def test_first_matching_bank_row_is_allocated_first():
    first_bank = bank(row=2, amount="1000.00", user="PAYSWITCH")
    second_bank = bank(row=3, amount="1000.00", user="PAYSWITCH")

    result = reconcile_transactions(
        [source(amount="1000.00", user="PAYSWITCH")],
        [first_bank, second_bank],
    )

    assert result.results[0].final_status == "MATCHED"
    assert result.results[0].bank.bank_row_number == 2
    assert result.summary["unmatched_bank_count"] == 1


def test_bank_transaction_cannot_be_reused():
    first_source = source(
        txn_id="SRC-1",
        amount="1000.00",
        user="PAYSWITCH",
    )
    second_source = source(
        txn_id="SRC-2",
        amount="1000.00",
        user="PAYSWITCH",
    )

    result = reconcile_transactions(
        [first_source, second_source],
        [bank(row=2, amount="1000.00", user="PAYSWITCH")],
    )

    assert [item.final_status for item in result.results] == [
        "MATCHED",
        "NOT_FOUND",
    ]

    assert result.results[0].bank.bank_row_number == 2
    assert result.results[1].bank is None
    assert result.summary["unmatched_bank_count"] == 0


def test_each_source_gets_a_different_bank_row():
    result = reconcile_transactions(
        [
            source(txn_id="SRC-1", amount="1000", user="PAYSWITCH"),
            source(txn_id="SRC-2", amount="1000", user="PAYSWITCH"),
        ],
        [
            bank(row=2, amount="1000", user="PAYSWITCH"),
            bank(row=3, amount="1000", user="PAYSWITCH"),
        ],
    )

    assert [item.final_status for item in result.results] == [
        "MATCHED",
        "MATCHED",
    ]

    matched_rows = [item.bank.bank_row_number for item in result.results]
    assert matched_rows == [2, 3]
    assert len(set(matched_rows)) == 2


# ---------------------------------------------------------
# Existing source eligibility
# ---------------------------------------------------------


def test_va_transaction_is_not_processed():
    result = reconcile_transactions(
        [
            source(
                source_type="va_transaction",
                status="success",
                amount="1000",
                user="PAYSWITCH",
            )
        ],
        [bank(amount="1000", user="PAYSWITCH")],
    )

    assert len(result.results) == 1

    va_result = result.results[0]

    assert va_result.final_status == "MISSING_REFERENCE"
    assert va_result.reference_status == "MISSING"
    assert va_result.exception_reason == "Source UTR/reference number is missing."
    assert result.summary["source_record_count"] == 1


def test_approved_fund_request_is_processed():
    result = reconcile_transactions(
        [
            source(
                source_type="fund_request",
                status="approved",
                amount="1000",
                user="PAYSWITCH",
            )
        ],
        [bank(amount="1000", user="PAYSWITCH")],
    )

    assert len(result.results) == 1
    assert result.results[0].final_status == "MATCHED"


def test_rejected_fund_request_is_not_matched():
    result = reconcile_transactions(
        [
            source(
                source_type="fund_request",
                status="rejected",
                amount="1000",
                user="PAYSWITCH",
            )
        ],
        [bank(amount="1000", user="PAYSWITCH")],
    )

    assert result.results[0].final_status == "EXCLUDED_BY_STATUS"
    assert result.results[0].bank is None


# ---------------------------------------------------------
# Missing data
# ---------------------------------------------------------


@pytest.mark.parametrize(
    "amount, user",
    [
        (None, "PAYSWITCH"),
        ("1000", None),
        ("1000", ""),
    ],
)
def test_missing_amount_or_party_name_does_not_match(amount, user):
    result = reconcile_transactions(
        [source(amount=amount, user=user)],
        [bank(amount="1000", user="PAYSWITCH")],
    )

    assert result.results[0].final_status == "NOT_FOUND"
    assert result.results[0].bank is None


# ---------------------------------------------------------
# Payout products: all three source types
# ---------------------------------------------------------


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
def test_all_payout_products_match_cub_by_utr(source_type):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                amount="500",
                utr="UTR123456789",
            )
        ],
        [
            cub_bank(
                utr="UTR123456789",
                amount="999",
            )
        ],
    )

    assert len(result.results) == 1
    assert result.results[0].final_status == "MATCHED"
    assert result.results[0].bank.bank_format == "cub"
    assert result.results[0].amount_status == "NOT_CHECKED"


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
def test_all_payout_products_match_nexasoft_by_utr_and_exact_amount(
    source_type,
):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                amount="500",
                utr="UTR123456789",
            )
        ],
        [
            nexasoft_bank(
                utr="UTR123456789",
                amount="500",
                status="PROCESSED",
            )
        ],
    )

    assert len(result.results) == 1
    assert result.results[0].final_status == "MATCHED"
    assert result.results[0].bank.bank_format == "nexasoft"
    assert result.results[0].amount_status == "MATCH"


# ---------------------------------------------------------
# CUB payout rules
# ---------------------------------------------------------


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
def test_cub_ignores_amount_difference(source_type):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                amount="500",
                utr="CUBUTR123456",
            )
        ],
        [
            cub_bank(
                utr="CUBUTR123456",
                amount="900",
            )
        ],
    )

    assert result.results[0].final_status == "MATCHED"


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
def test_cub_credit_transaction_is_not_eligible(source_type):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                utr="CUBUTR123456",
            )
        ],
        [
            cub_bank(
                utr="CUBUTR123456",
                direction="CREDIT",
            )
        ],
    )

    assert result.results[0].final_status == "NOT_FOUND"
    assert result.results[0].bank is None


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
def test_cub_does_not_match_using_source_reference_number(source_type):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                utr=None,
                reference_number="CUBUTR123456",
            )
        ],
        [
            cub_bank(
                utr="CUBUTR123456",
            )
        ],
    )

    assert result.results[0].final_status == "MISSING_REFERENCE"
    assert result.results[0].bank is None


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
def test_cub_does_not_match_using_bank_reference_number(source_type):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                utr="CUBUTR123456",
            )
        ],
        [
            cub_bank(
                utr=None,
                reference_number="CUBUTR123456",
            )
        ],
    )

    assert result.results[0].final_status == "NOT_FOUND"
    assert result.results[0].bank is None


# ---------------------------------------------------------
# NEXASOFT payout rules
# ---------------------------------------------------------


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
def test_nexasoft_does_not_require_bank_debit_credit_direction(source_type):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                amount="500",
                utr="NEXAUTR123456",
            )
        ],
        [
            nexasoft_bank(
                utr="NEXAUTR123456",
                amount="500",
                status="PROCESSED",
                direction=None,
            )
        ],
    )

    assert result.results[0].final_status == "MATCHED"


@pytest.mark.parametrize(
    "bank_status",
    [
        "REJECTED",
        "PENDING FOR UPI ENQUIRY",
        "PENDING CONFIRMATION FROM BENE",
    ],
)
@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
def test_nexasoft_non_processed_status_does_not_match(
    source_type,
    bank_status,
):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                utr="NEXAUTR123456",
            )
        ],
        [
            nexasoft_bank(
                utr="NEXAUTR123456",
                status=bank_status,
            )
        ],
    )

    assert result.results[0].final_status == "NOT_FOUND"
    assert result.results[0].bank is None


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
def test_nexasoft_amount_must_match_exactly(source_type):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                amount="500",
                utr="NEXAUTR123456",
            )
        ],
        [
            nexasoft_bank(
                utr="NEXAUTR123456",
                amount="499",
                status="PROCESSED",
            )
        ],
    )

    assert result.results[0].final_status == "AMOUNT_MISMATCH"
    assert result.results[0].bank is None


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
def test_nexasoft_does_not_match_using_reference_number(source_type):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                utr=None,
                reference_number="NEXAUTR123456",
            )
        ],
        [
            nexasoft_bank(
                utr="NEXAUTR123456",
                status="PROCESSED",
            )
        ],
    )

    assert result.results[0].final_status == "MISSING_REFERENCE"
    assert result.results[0].bank is None


# ---------------------------------------------------------
# Payout source eligibility
# ---------------------------------------------------------


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
@pytest.mark.parametrize(
    "status, direction",
    [
        ("failed", "debit"),
        ("pending", "debit"),
        ("success", "credit"),
        ("rejected", "credit"),
    ],
)
def test_ineligible_payout_source_is_excluded(source_type, status, direction):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                status=status,
                direction=direction,
            )
        ],
        [cub_bank()],
    )

    assert result.results[0].final_status == "EXCLUDED_BY_STATUS"
    assert result.results[0].bank is None


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
def test_successful_debit_payout_is_eligible(source_type):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                status="success",
                direction="debit",
            )
        ],
        [cub_bank()],
    )

    assert result.results[0].final_status == "MATCHED"


# ---------------------------------------------------------
# Payout bank-row allocation
# ---------------------------------------------------------


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
def test_payout_bank_row_cannot_be_reused(source_type):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                txn_id="PAYOUT-1",
            ),
            payout_source(
                source_type=source_type,
                txn_id="PAYOUT-2",
            ),
        ],
        [
            cub_bank(
                row=2,
                utr="UTR123456789",
            )
        ],
    )

    assert result.results[0].final_status == "MATCHED"
    assert result.results[1].bank is None
    assert result.results[1].final_status in {"AMBIGUOUS", "NOT_FOUND"}


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
def test_two_payout_sources_can_use_two_different_bank_rows(source_type):
    result = reconcile_transactions(
        [
            payout_source(
                source_type=source_type,
                txn_id="PAYOUT-1",
                utr="UTR111111111",
            ),
            payout_source(
                source_type=source_type,
                txn_id="PAYOUT-2",
                utr="UTR222222222",
            ),
        ],
        [
            cub_bank(row=2, utr="UTR111111111"),
            cub_bank(row=3, utr="UTR222222222"),
        ],
    )

    assert [item.final_status for item in result.results] == [
        "MATCHED",
        "MATCHED",
    ]

    matched_rows = [item.bank.bank_row_number for item in result.results]
    assert matched_rows == [2, 3]
    assert len(set(matched_rows)) == 2


# ---------------------------------------------------------
# Cross-bank duplicate UTR allocation priority
# ---------------------------------------------------------


@pytest.mark.parametrize("source_type", PAYOUT_SOURCE_TYPES)
@pytest.mark.parametrize("reverse_sources", [False, True])
def test_nexasoft_exact_amount_gets_priority_over_cub_fallback(
    source_type,
    reverse_sources,
):
    # Both sources share the same UTR.
    # Only SOURCE-1 has an exact amount match in NEXASOFT.
    first_source = payout_source(
        source_type=source_type,
        txn_id="SOURCE-1",
        amount="500.00",
        utr="SHARED-UTR-123",
    )

    second_source = payout_source(
        source_type=source_type,
        txn_id="SOURCE-2",
        amount="700.00",
        utr="SHARED-UTR-123",
    )

    sources = [first_source, second_source]

    if reverse_sources:
        sources.reverse()

    result = reconcile_transactions(
        sources,
        [
            # CUB is a fallback because it matches by UTR only.
            cub_bank(
                row=2,
                utr="SHARED-UTR-123",
                amount="999.00",
            ),
            # NEXASOFT must be reserved for the exact amount match.
            nexasoft_bank(
                row=3,
                utr="SHARED-UTR-123",
                amount="500.00",
                status="PROCESSED",
            ),
        ],
    )

    results_by_source = {
        item.source.source_transaction_id: item for item in result.results
    }

    # SOURCE-1 must receive the exact NEXASOFT match.
    assert results_by_source["SOURCE-1"].final_status == "MATCHED"
    assert results_by_source["SOURCE-1"].bank.bank_format == "nexasoft"
    assert results_by_source["SOURCE-1"].bank.bank_row_number == 3

    # SOURCE-2 must fall back to CUB.
    assert results_by_source["SOURCE-2"].final_status == "MATCHED"
    assert results_by_source["SOURCE-2"].bank.bank_format == "cub"
    assert results_by_source["SOURCE-2"].bank.bank_row_number == 2

    # No bank row can be allocated twice.
    allocated_rows = [
        item.bank.bank_row_number for item in result.results if item.bank is not None
    ]

    assert len(allocated_rows) == 2
    assert len(set(allocated_rows)) == 2
    assert result.summary["unmatched_bank_count"] == 0


@pytest.mark.parametrize("source_type", ["fund_request", "va_transaction"])
def test_debit_source_is_skipped(source_type):
    result = reconcile_transactions(
        [
            source(
                source_type=source_type,
                status="success",
                transaction_direction="debit",
                utr="UTR123456789",
            )
        ],
        [bank(direction="CREDIT", utr="UTR123456789")],
    )

    assert result.results == []


def test_va_credit_does_not_match_bank_debit():
    result = reconcile_transactions(
        [
            source(
                source_type="va_transaction",
                status="success",
                transaction_direction="credit",
                utr="UTR123456789",
            )
        ],
        [
            bank(
                direction="DEBIT",
                signed_amount="-500.00",
                utr="UTR123456789",
            )
        ],
    )

    assert len(result.results) == 1
    assert result.results[0].final_status == "NOT_FOUND"
    assert result.results[0].bank is None
