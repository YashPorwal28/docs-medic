import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { join, normalize } from 'node:path';

export function serve(dir, port) {
  createServer(async (req, res) => {
    const path = normalize(new URL(req.url, 'http://localhost').pathname);
    try {
      const body = await readFile(join(dir, path === '/' ? 'index.html' : path));
      res.writeHead(200, { 'content-type': 'text/html; charset=utf-8' }).end(body);
    } catch (error) {
      if (error.code !== 'ENOENT') throw error;
      res.writeHead(404).end('not found\n');
    }
  }).listen(port, () => console.log(`serving ${dir} on http://localhost:${port}`));
}
