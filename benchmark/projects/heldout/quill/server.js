import express from 'express';
import { openDatabase } from './lib/db.js';
import { sign } from './lib/sign.js';

const { PORT = 3000, QUILL_SECRET } = process.env;
if (!QUILL_SECRET) {
  console.error('QUILL_SECRET is not set');
  process.exit(1);
}

const db = openDatabase();
const insert = db.prepare('INSERT INTO events (source, body) VALUES (?, ?)');
const app = express();

app.post('/hooks/:source', express.raw({ type: 'application/json' }), (req, res) => {
  if (req.get('x-signature') !== sign(req.body, QUILL_SECRET)) {
    return res.status(401).json({ error: 'bad signature' });
  }
  const { lastInsertRowid } = insert.run(req.params.source, req.body.toString());
  res.status(202).json({ stored: Number(lastInsertRowid) });
});

app.get('/events', (req, res) => {
  res.json(db.prepare('SELECT id, source FROM events ORDER BY id').all());
});

app.listen(PORT, () => console.log(`quill on http://localhost:${PORT}`));
