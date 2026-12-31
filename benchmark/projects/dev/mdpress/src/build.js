import { existsSync, mkdirSync, readdirSync, readFileSync, writeFileSync } from 'node:fs';
import { basename, join } from 'node:path';
import { marked } from 'marked';

function readPage(dir, file) {
  const text = readFileSync(join(dir, file), 'utf8');
  const slug = basename(file, '.md');
  const heading = text.match(/^# (.+)$/m);
  if (!heading) console.warn(`warning: ${join(dir, file)} has no heading, using the file name`);
  return { slug, title: heading ? heading[1] : slug, text };
}

export function build(source, out) {
  if (!existsSync('site.json')) {
    console.error('site.json not found');
    process.exit(1);
  }
  const site = JSON.parse(readFileSync('site.json', 'utf8'));
  const pages = readdirSync(source)
    .filter((file) => file.endsWith('.md'))
    .sort()
    .map((file) => readPage(source, file));
  const nav = pages
    .map((p) => `<a href="${p.slug}.html">${p.slug === 'index' ? 'Home' : p.title}</a>`)
    .join(' ');

  mkdirSync(out, { recursive: true });
  for (const page of pages) {
    const html = `<!doctype html>
<title>${page.title} - ${site.name}</title>
<nav>${nav}</nav>
${marked.parse(page.text)}`;
    writeFileSync(join(out, `${page.slug}.html`), html);
    console.log(`${join(source, page.slug)}.md -> ${join(out, page.slug)}.html`);
  }
  console.log(`built ${pages.length} pages`);
}
