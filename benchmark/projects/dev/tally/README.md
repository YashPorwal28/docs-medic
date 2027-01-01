# tally

Adds up CSV exports from your bank by category, month or payee.

## Install

```sh
git clone https://github.com/dkovacs/tally.git
cd tally
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

## Check the install

```sh
pytest -q
tally sum sample/march.csv
```

You should see:

```
groceries       86.40
transport       31.00
```

Save the totals per month for your records:

```sh
tally sum sample/march.csv --by month > monthly.txt
```

## CSV format

One row per transaction with the columns `date`, `payee`, `category` and `amount`.
Dates are `YYYY-MM-DD`.
