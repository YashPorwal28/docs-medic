import { existsSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { dirname } from 'node:path';

const FILE = process.env.STORE_FILE ?? 'data/links.json';

export function allLinks() {
  return existsSync(FILE) ? JSON.parse(readFileSync(FILE, 'utf8')) : [];
}

export function findLink(code) {
  return allLinks().find((link) => link.code === code);
}

export function addLink(code, url) {
  const links = allLinks().filter((link) => link.code !== code);
  links.push({ code, url });
  mkdirSync(dirname(FILE), { recursive: true });
  writeFileSync(FILE, JSON.stringify(links, null, 2));
}
