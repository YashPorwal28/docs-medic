import argparse
import datetime as dt
import sys
from pathlib import Path

import yaml
from jinja2 import Environment, FileSystemLoader

HERE = Path(__file__).parent


def load_team():
    path = HERE / "team.yaml"
    if not path.exists():
        sys.exit("team.yaml not found")
    return yaml.safe_load(path.read_text())


def schedule(people, start, weeks):
    return [(start + dt.timedelta(weeks=i), people[i % len(people)]) for i in range(weeks)]


def check(team):
    people = team.get("people") or []
    errors = []
    if len(people) < 2:
        errors.append("need at least two people")
    if len(set(people)) != len(people):
        errors.append("a name is listed twice")
    for message in errors:
        print(message, file=sys.stderr)
    print(f"team.yaml: {len(people)} people, {len(errors)} errors")
    return 1 if errors else 0


def main():
    parser = argparse.ArgumentParser(prog="rota")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("check")
    make = commands.add_parser("schedule")
    make.add_argument("--start", type=dt.date.fromisoformat, required=True)
    make.add_argument("--weeks", type=int, default=4)
    make.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()

    team = load_team()
    if args.command == "check":
        return check(team)
    env = Environment(loader=FileSystemLoader(HERE / "templates"), trim_blocks=True)
    rows = schedule(team["people"], args.start, args.weeks)
    args.out.write_text(env.get_template("week.txt.j2").render(name=team["name"], rows=rows))
    print(f"wrote {args.out} ({args.weeks} weeks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
