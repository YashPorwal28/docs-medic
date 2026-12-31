import { copyFileSync, mkdirSync, readFileSync, writeFileSync } from 'node:fs';
import { parse } from 'yaml';

const here = (path) => new URL(path, import.meta.url);

mkdirSync(here('dist'), { recursive: true });
copyFileSync(here('src/index.js'), here('dist/index.js'));
const recipes = parse(readFileSync(here('../../recipes.yaml'), 'utf8'));
writeFileSync(here('dist/recipes.json'), JSON.stringify(recipes));
console.log(`compiled ${Object.keys(recipes).length} recipes`);
