from decimal import Decimal

from tally.core import totals


def test_totals_by_month():
    rows = [
        {"date": "2026-03-31", "amount": "1.10"},
        {"date": "2026-04-01", "amount": "2.20"},
        {"date": "2026-04-30", "amount": "0.05"},
    ]
    assert totals(rows, "month") == {"2026-03": Decimal("1.10"), "2026-04": Decimal("2.25")}
