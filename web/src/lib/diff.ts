export type DiffLine =
  | { kind: "context"; before: number; after: number; text: string }
  | { kind: "removed"; before: number; text: string }
  | { kind: "added"; after: number; text: string }
  | { kind: "hunk"; text: string }
  | { kind: "note"; text: string };

export interface DiffFile {
  path: string;
  lines: DiffLine[];
}

const HUNK = /^@@ -(\d+)(?:,(\d+))? \+(\d+)(?:,(\d+))? @@/;

/** Parses a unified diff. Hunk line counts decide where a hunk ends, so a removed line
 * that itself starts with "--" is not mistaken for a file header. */
export function parseDiff(diff: string): DiffFile[] {
  const files: DiffFile[] = [];
  let file: DiffFile | undefined;
  let before = 0;
  let after = 0;
  let beforeLeft = 0;
  let afterLeft = 0;

  for (const line of diff.split("\n")) {
    if (file && line.startsWith("\\")) {
      file.lines.push({ kind: "note", text: line.slice(2) });
    } else if (file && (beforeLeft > 0 || afterLeft > 0)) {
      const text = line.slice(1);
      if (line.startsWith("-")) {
        file.lines.push({ kind: "removed", before: before++, text });
        beforeLeft--;
      } else if (line.startsWith("+")) {
        file.lines.push({ kind: "added", after: after++, text });
        afterLeft--;
      } else {
        file.lines.push({ kind: "context", before: before++, after: after++, text });
        beforeLeft--;
        afterLeft--;
      }
    } else if (line.startsWith("+++ ")) {
      file = { path: line.slice(4).split("\t")[0]!.replace(/^b\//, ""), lines: [] };
      files.push(file);
    } else {
      const hunk = HUNK.exec(line);
      if (file && hunk) {
        before = Number(hunk[1]);
        beforeLeft = Number(hunk[2] ?? 1);
        after = Number(hunk[3]);
        afterLeft = Number(hunk[4] ?? 1);
        file.lines.push({ kind: "hunk", text: line });
      }
    }
  }
  return files;
}
