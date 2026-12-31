import { readFileSync } from 'node:fs';

const recipes = JSON.parse(readFileSync(new URL('./recipes.json', import.meta.url)));

function parseAmount(text) {
  const match = /^(\d+)(g|ml)?$/.exec(text);
  if (!match) throw new Error(`cannot read amount "${text}"`);
  return { quantity: Number(match[1]), unit: match[2] ?? '' };
}

export function add(stock, item, amount) {
  const { quantity, unit } = parseAmount(amount);
  const have = stock[item]?.quantity ?? 0;
  return { ...stock, [item]: { quantity: have + quantity, unit } };
}

export function cook(stock, name) {
  if (!recipes[name]) throw new Error(`no recipe called ${name}`);
  const left = { ...stock };
  for (const [item, amount] of Object.entries(recipes[name])) {
    const { quantity, unit } = parseAmount(amount);
    const have = left[item]?.quantity ?? 0;
    if (have < quantity) throw new Error(`not enough ${item}`);
    left[item] = { quantity: have - quantity, unit };
  }
  return left;
}

export function lines(stock) {
  return Object.keys(stock)
    .sort()
    .map((item) => `${item}  ${stock[item].quantity}${stock[item].unit}`);
}
