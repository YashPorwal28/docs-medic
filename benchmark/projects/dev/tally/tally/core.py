import csv
from collections import defaultdict
from decimal import Decimal


def read_rows(path):
    with open(path, newline="") as handle:
        return list(csv.DictReader(handle))


def totals(rows, by):
    sums = defaultdict(Decimal)
    for row in rows:
        key = row["date"][:7] if by == "month" else row[by]
        sums[key] += Decimal(row["amount"])
    return dict(sums)
