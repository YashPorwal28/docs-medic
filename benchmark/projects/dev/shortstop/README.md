# shortstop

Short links for your team. One Node process, one JSON file.

## Quick start

```sh
git clone https://github.com/mreyes/shortstop.git
cd shortstop
npm install
cat > .env <<'EOF'
PORT=4310
ADMIN_KEY=letmein
EOF
npm run seed
npm start
```

The seed script adds two links and prints `seeded 2 links`.

## Add a link

With the server running:

```sh
curl -s -X POST http://localhost:4310/api/links -H "x-admin-key: letmein" -H "content-type: application/json" -d '{"code": "mdn", "url": "https://developer.mozilla.org/"}'
```

You should see:

```
{"code":"mdn","url":"https://developer.mozilla.org/"}
```

List everything:

```sh
curl -s http://localhost:4310/api/links
```

Visiting `http://localhost:4310/mdn` now redirects you.
