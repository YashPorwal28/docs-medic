import { openDatabase } from '../lib/db.js';

openDatabase().exec(
  'CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY, source TEXT NOT NULL, body TEXT NOT NULL)',
);
console.log('migrated var/quill.db');
