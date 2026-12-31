import click

from tally.core import read_rows, totals


@click.group()
def main():
    """Totals for bank and card CSV exports."""


@main.command("sum")
@click.argument("files", nargs=-1, required=True, type=click.Path(exists=True, dir_okay=False))
@click.option("--by", type=click.Choice(["category", "month", "payee"]), default="category")
def sum_command(files, by):
    rows = [row for path in files for row in read_rows(path)]
    for name, amount in sorted(totals(rows, by).items()):
        click.echo(f"{name:<12}{amount:>9}")
