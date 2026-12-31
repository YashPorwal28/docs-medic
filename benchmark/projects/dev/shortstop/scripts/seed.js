import { addLink } from '../lib/store.js';

const starters = [
  ['docs', 'https://nodejs.org/docs/latest/api/'],
  ['nodejs', 'https://nodejs.org/en'],
];

for (const [code, url] of starters) addLink(code, url);
console.log(`seeded ${starters.length} links`);
