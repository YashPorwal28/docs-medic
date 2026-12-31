#!/usr/bin/env node
import { existsSync, readFileSync, writeFileSync } from 'node:fs';
import { parseArgs } from 'node:util';
import { add, cook, lines } from '@pantry/core';

const { values, positionals } = parseArgs({
  allowPositionals: true,
  options: { file: { type: 'string', default: 'pantry.json' } },
});
const [command, name, amount] = positionals;
const stock = existsSync(values.file) ? JSON.parse(readFileSync(values.file, 'utf8')) : {};
const save = (next) => writeFileSync(values.file, JSON.stringify(next, null, 2));

if (command === 'add') {
  save(add(stock, name, amount));
  console.log(`added ${amount} ${name}`);
} else if (command === 'cook') {
  save(cook(stock, name));
  console.log(`cooked ${name}`);
} else if (command === 'list') {
  console.log(lines(stock).join('\n'));
} else {
  console.error('usage: pantry add <item> <amount> | cook <recipe> | list');
  process.exit(2);
}
