# quill

A webhook inbox. It checks the HMAC signature on each delivery, stores the body in SQLite
and lets you read it back, so you can replay what GitHub sent while your real service was down.

Requires Node 24 (uses the built-in `node:sqlite`).

## Install

```sh
npm install
```

## Configure

Create `.env` with:

```ini
QUILL_SECRET=dev-secret
PORT=8787
```

## Database

The database lives under `var/`, which git ignores.

```sh
mkdir -p var
npm run migrate
```

## Run

```sh
npm start
```

With the server up, send the sample delivery from another shell:

```sh
npm run send
```

It prints the status and response:

```
202 {"stored":1}
```

Save what was received and read it back:

```sh
curl -s http://localhost:8787/events -o events.json
cat events.json
```

You should see:

```
[{"id":1,"source":"github"}]
```
