import sqlite3

import click
from flask import current_app, g


def connect():
    if "db" not in g:
        g.db = sqlite3.connect(current_app.config["DATABASE"])
        g.db.row_factory = sqlite3.Row
    return g.db


def close(_error=None):
    conn = g.pop("db", None)
    if conn is not None:
        conn.close()


@click.command("init-db")
def init_db_command():
    with current_app.open_resource("schema.sql") as schema:
        connect().executescript(schema.read().decode())
    click.echo("database ready")
