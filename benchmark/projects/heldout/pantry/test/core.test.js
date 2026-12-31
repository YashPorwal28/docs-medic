import assert from 'node:assert/strict';
import { test } from 'node:test';
import { add, cook, lines } from '@pantry/core';

test('cooking uses up ingredients', () => {
  const stock = add(add({}, 'rice', '500g'), 'eggs', '6');
  assert.deepEqual(lines(cook(stock, 'fried-rice')), ['eggs  4', 'rice  300g']);
});

test('cooking without enough stock is refused', () => {
  assert.throws(() => cook(add({}, 'eggs', '1'), 'omelette'), /not enough eggs/);
});
