import argparse
import os
import tomllib
from pathlib import Path

import requests
from tabulate import tabulate


def probe(target):
    try:
        response = requests.get(target["url"], timeout=3)
    except requests.RequestException:
        return [target["name"], "down", "-"]
    return [target["name"], "up" if response.ok else "down", response.status_code]


def main():
    parser = argparse.ArgumentParser(prog="beacon")
    parser.add_argument("command", choices=["check"])
    parser.add_argument("--out", type=Path)
    args = parser.parse_args()

    with open(os.environ.get("BEACON_CONFIG", "beacon.toml"), "rb") as handle:
        targets = tomllib.load(handle)["target"]
    rows = [probe(target) for target in targets]
    table = tabulate(rows, headers=["name", "state", "code"], tablefmt="github")
    if args.out:
        args.out.write_text(table + "\n")
    print(table)
    print(f"{sum(row[1] == 'up' for row in rows)}/{len(rows)} up")


main()
