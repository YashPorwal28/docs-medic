import express from 'express';
import { addLink, allLinks, findLink } from './lib/store.js';

const { PORT = 3000, ADMIN_KEY } = process.env;
if (!ADMIN_KEY) {
  console.error('ADMIN_KEY is not set, refusing to start');
  process.exit(1);
}

const app = express();
app.use(express.json());

app.get('/api/links', (req, res) => res.json(allLinks()));

app.post('/api/links', (req, res) => {
  if (req.get('x-admin-key') !== ADMIN_KEY) return res.status(401).json({ error: 'bad key' });
  const { code, url } = req.body;
  if (!/^[a-z0-9-]+$/.test(code ?? '') || !URL.canParse(url)) {
    return res.status(400).json({ error: 'need a code and a url' });
  }
  addLink(code, url);
  res.status(201).json({ code, url });
});

app.get('/:code', (req, res) => {
  const link = findLink(req.params.code);
  if (!link) return res.status(404).send('no such link\n');
  res.redirect(link.url);
});

app.listen(PORT, () => console.log(`shortstop on http://localhost:${PORT}`));
