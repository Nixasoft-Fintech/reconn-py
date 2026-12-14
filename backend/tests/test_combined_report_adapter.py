
import pandas as pd

from app.adapters.combined_report_adapter import CombinedReportAdapter


def test_combined_report_adapter_classifies_five_products():
    frame = pd.DataFrame(
        [
            {
                "ID": "1",
                "UTR": "ABC123",
                "Amount": 1000,
                "Status": "success",
                "Product": "fundrequest",
                "TransType": "credit",
                "CreatedAt": "2026-12-10 10:00:00",
                "VENDOR": "NIXA",
                "Username": "MAHIDHAR",
            },
            {
                "ID": "2",
                "UTR": "DEF456",
                "Amount": 2000,
                "Status": "success",
                "Product": "vatransaction",
                "TransType": "credit",
                "CreatedAt": "2026-12-10 10:00:00",
                "VENDOR": "NIXA",
                "Username": "MAHIDHAR",
            },
            {
                "ID": "3",
                "UTR": "GHI789",
                "Amount": 3000,
                "Status": "success",
                "Product": "payout",
                "TransType": "debit",
                "CreatedAt": "2026-12-10 10:00:00",
                "VENDOR": "NIXA",
                "Username": "MAHIDHAR",
            },
            {
                "ID": "4",
                "UTR": "JKL123",
                "Amount": 4000,
                "Status": "success",
                "Product": "nxpaypayout",
                "TransType": "debit",
                "CreatedAt": "2026-12-10 10:00:00",
                "VENDOR": "NIXA",
                "Username": "MAHIDHAR",
            },
            {
                "ID": "5",
                "UTR": "MNO456",
                "Amount": 5000,
                "Status": "success",
                "Product": "upi-payout",
                "TransType": "debit",
                "CreatedAt": "2026-12-10 10:00:00",
                "VENDOR": "NIXA",
                "Username": "MAHIDHAR",
            },
        ]
    )

    transactions = CombinedReportAdapter().normalize(frame)

    assert len(transactions) == 5
    assert [item.source_type for item in transactions] == [
        "fund_request",
        "va_transaction",
        "payout",
        "nxpayout",
        "upi_payout",
    ]
    assert transactions[0].raw_data["_transaction_direction"] == "credit"
    assert transactions[2].raw_data["_transaction_direction"] == "debit"
