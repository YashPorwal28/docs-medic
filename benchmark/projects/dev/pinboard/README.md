# Pinboard

Pinboard keeps your bookmarks in a SQLite file and serves them over a tiny HTTP API.
I wrote it because I wanted something I could back up with `cp`.

## Running it locally

Start with a virtual environment so nothing lands in your system Python.

```bash
python3 -m venv .venv
source .venv/bin/activate
```

Install the two dependencies. Pip may mention that a newer version of itself exists;
you can ignore that.

```bash
pip install -r requirements.txt
```

Settings are read from a `.env` file in the project root. The token protects
writes, and the owner name shows up in `/stats`.

Create `.env` with:

```
PINBOARD_TOKEN=dev-token
PINBOARD_OWNER=sam
```

Now create the database. This is safe to repeat.

```bash
flask --app pinboard init-db
```

Start the server. It stays in the foreground, so use a second terminal for the rest.

```bash
flask --app pinboard run --port 5055
```

Add your first pin:

```bash
curl -s -X POST http://localhost:5055/pins -H "Authorization: Bearer dev-token" -H "Content-Type: application/json" -d '{"url": "https://docs.python.org/3/", "title": "Python docs"}'
```

You should see:

```
{"id":1}
```

Then list what you have saved:

```bash
curl -s http://localhost:5055/pins
```

The list is newest first. To back up your pins, copy `pinboard.db` somewhere safe.
