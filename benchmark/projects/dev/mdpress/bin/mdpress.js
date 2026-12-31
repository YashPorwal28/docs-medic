#!/usr/bin/env node
import { build } from '../src/build.js';
import { serve } from '../src/serve.js';

const [command, ...args] = process.argv.slice(2);

if (command === 'build') build(args[0], args[1]);
else if (command === 'serve') serve(args[0], Number(args[1]));
else {
  console.error('usage: mdpress build <content> <out> | mdpress serve <dir> <port>');
  process.exit(2);
}
