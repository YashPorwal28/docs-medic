import os

from dotenv import load_dotenv
from flask import Flask, jsonify, request

from pinboard import db


def create_app():
    load_dotenv()
    app = Flask(__name__)
    token = os.environ["PINBOARD_TOKEN"]
    owner = os.environ.get("PINBOARD_OWNER", "anonymous")
    app.config["DATABASE"] = os.environ.get("PINBOARD_DB", "pinboard.db")
    app.teardown_appcontext(db.close)
    app.cli.add_command(db.init_db_command)

    @app.get("/pins")
    def list_pins():
        rows = db.connect().execute("SELECT id, url, title FROM pins ORDER BY id DESC")
        return jsonify([dict(row) for row in rows])

    @app.post("/pins")
    def add_pin():
        if request.headers.get("Authorization") != f"Bearer {token}":
            return jsonify(error="bad token"), 401
        pin = request.get_json()
        conn = db.connect()
        cursor = conn.execute(
            "INSERT INTO pins (url, title) VALUES (?, ?)", (pin["url"], pin.get("title", ""))
        )
        conn.commit()
        return jsonify(id=cursor.lastrowid), 201

    @app.get("/stats")
    def stats():
        count = db.connect().execute("SELECT COUNT(*) FROM pins").fetchone()[0]
        return jsonify(owner=owner, count=count)

    return app
