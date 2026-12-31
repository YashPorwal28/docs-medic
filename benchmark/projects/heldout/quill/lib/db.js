import { DatabaseSync } from 'node:sqlite';

export const openDatabase = () => new DatabaseSync('var/quill.db');
