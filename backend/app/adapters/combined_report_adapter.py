
from __future__ import annotations

import pandas as pd

from app.adapters.base import BaseSourceAdapter, AdapterError
from app.models.transaction import SourceTransaction
from app.utils.normalizer import (
    clean_text,
    normalize_reference,
    normalize_status,
    normalize_user,
    parse_amount,
    parse_datetime,
)


PRODUCT_MAP = {
    "fundrequest": "fund_request",
    "vatransaction": "va_transaction",
    "payout": "payout",
    "nxpaypayout": "nxpayout",
    "upi-payout": "upi_payout",
}


class CombinedReportAdapter(BaseSourceAdapter):
    """Normalize the single organization report containing all products."""

    source_type = "combined_report"

    required_columns = (
        "ID",
        "Amount",
        "Status",
        "Product",
        "TransType",
    )

    def normalize(self, frame: pd.DataFrame) -> list[SourceTransaction]:
        transactions: list[SourceTransaction] = []

        # Normalize column names for case-insensitive access.
        column_map = {
            str(column).strip().casefold(): column
            for column in frame.columns
        }

        def get_value(row: pd.Series, name: str):
            column = column_map.get(name.casefold())
            return row.get(column) if column is not None else None

        for row_number, (_, row) in enumerate(frame.iterrows(), start=2):
            raw = self.row_dict(row)

            product_value = clean_text(get_value(row, "Product"))
            if not product_value:
                continue

            product_key = product_value.casefold().strip()
            source_type = PRODUCT_MAP.get(product_key)

            # Ignore products outside the five supported product types.
            if source_type is None:
                continue

            utr = normalize_reference(get_value(row, "UTR"))
            transaction_id = (
                clean_text(get_value(row, "ID"))
                or clean_text(get_value(row, "TxnID"))
            )

            transactions.append(
                SourceTransaction(
                    source_type=source_type,
                    source_transaction_id=transaction_id,
                    utr=utr,
                    reference_number=utr,
                    amount=parse_amount(get_value(row, "Amount")),
                    user=(
                        normalize_user(get_value(row, "VENDOR"))
                        or normalize_user(get_value(row, "Username"))
                    ),
                    transaction_date=parse_datetime(
                        get_value(row, "CreatedAt")
                    ),
                    status=normalize_status(get_value(row, "Status")),
                    source_row_number=row_number,
                    raw_data={
                        **raw,
                        "_product": product_key,
                        "_transaction_direction": (
                            clean_text(get_value(row, "TransType")) or ""
                        ).casefold(),
                    },
                )
            )

        return transactions
