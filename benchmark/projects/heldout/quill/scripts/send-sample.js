import { readFileSync } from 'node:fs';
import { sign } from '../lib/sign.js';

const { PORT = 3000, QUILL_SECRET } = process.env;
const body = readFileSync(process.argv[2]);

const response = await fetch(`http://localhost:${PORT}/hooks/github`, {
  method: 'POST',
  headers: { 'content-type': 'application/json', 'x-signature': sign(body, QUILL_SECRET) },
  body,
});
console.log(response.status, await response.text());
