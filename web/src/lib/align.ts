import type { Step } from "./types";

export interface AlignedRow<T> {
  before: T | null;
  after: T | null;
}

const key = (step: Step) => `${step.kind}\0${step.command}\0${step.write_content ?? ""}`;

/**
 * Pairs the steps of two runs of a guide. A repair can edit, add or reorder steps, so
 * unchanged commands anchor the pairs and what lies between them is paired in order.
 */
export function alignRuns<T extends { step: Step }>(
  before: T[],
  after: T[],
): AlignedRow<T>[] {
  const common = Array.from({ length: before.length + 1 }, () =>
    new Array<number>(after.length + 1).fill(0),
  );
  const same = (i: number, j: number) => key(before[i]!.step) === key(after[j]!.step);
  for (let i = before.length - 1; i >= 0; i--) {
    for (let j = after.length - 1; j >= 0; j--) {
      common[i]![j] = same(i, j)
        ? common[i + 1]![j + 1]! + 1
        : Math.max(common[i + 1]![j]!, common[i]![j + 1]!);
    }
  }

  const rows: AlignedRow<T>[] = [];
  let removed: T[] = [];
  let added: T[] = [];
  const flush = () => {
    for (let k = 0; k < Math.max(removed.length, added.length); k++) {
      rows.push({ before: removed[k] ?? null, after: added[k] ?? null });
    }
    removed = [];
    added = [];
  };
  let i = 0;
  let j = 0;
  while (i < before.length || j < after.length) {
    if (i < before.length && j < after.length && same(i, j)) {
      flush();
      rows.push({ before: before[i++]!, after: after[j++]! });
    } else if (j >= after.length || (i < before.length && common[i + 1]![j]! >= common[i]![j + 1]!)) {
      removed.push(before[i++]!);
    } else {
      added.push(after[j++]!);
    }
  }
  flush();
  return rows;
}
