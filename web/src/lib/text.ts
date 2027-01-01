// Repository, command and model text is untrusted. React escapes it; these deal with what
// would still mislead a reader: control characters and invisible or reordering marks.

const ANSI = /\x1b(?:\[[0-?]*[ -/]*[@-~]|\][^\x07\x1b]*(?:\x07|\x1b\\)|[@-_])/g;
const CONTROL = /[\x00-\x08\x0b-\x1f\x7f-\x9f]/g;
// Controls, bidi marks, and characters that render as nothing. The first branch keeps the
// England, Scotland and Wales flags, which are spelled with tag characters. Joiners are needed
// in emoji and some scripts, so they are marked only beside ASCII.
const HIDDEN =
  /(\u{1f3f4}\u{e0067}\u{e0062}(?:\u{e0065}\u{e006e}\u{e0067}|\u{e0073}\u{e0063}\u{e0074}|\u{e0077}\u{e006c}\u{e0073})\u{e007f})|[\x00-\x08\x0b-\x1f\x7f-\x9f\u00ad\u034f\u061c\u115f\u1160\u180e\u200b\u200e\u200f\u2028-\u202e\u2060-\u2064\u2066-\u206f\u2800\u3164\ufeff\ufff9-\ufffb\uffa0\u{e0000}-\u{e007f}\u{e0100}-\u{e01ef}]|(?<=[\x20-\x7e])[\u200c\u200d]|[\u200c\u200d](?=[\x20-\x7e])/gu;
// The lookbehind keeps a long run of carriage returns from being rescanned at every one.
const TRAILING_CR = /(?<!\r)\r+(?=\n|$)/g;

/** For commands, documents and diffs: nothing is removed, so nothing can be hidden. */
export function clean(text: string): string {
  return text
    .replace(TRAILING_CR, "")
    .replace(HIDDEN, (mark, flag?: string) =>
      flag ? mark : `<U+${mark.codePointAt(0)!.toString(16).toUpperCase().padStart(4, "0")}>`,
    );
}

/** For program output, shown the way a terminal would have left it. */
export function cleanOutput(text: string): string {
  return clean(
    text
      .replace(ANSI, "")
      .replace(TRAILING_CR, "")
      // A bare carriage return redraws the line, as progress bars do.
      .split("\n")
      .map((line) => line.slice(line.lastIndexOf("\r") + 1))
      .join("\n")
      .replace(CONTROL, ""),
  );
}

/** Splits on `quoted` spans; odd entries are code. If any backtick is left over, as when a
 * command uses them itself, the pairing is a guess, so the text is returned whole. */
export function inlineCode(text: string): string[] {
  const parts = text.split(/(?<=^|\s|\()`([^`]+)`(?=$|[\s.,:;)])/);
  return parts.some((part, index) => index % 2 === 0 && part.includes("`")) ? [text] : parts;
}

/** A finding is a sentence, sometimes followed by output. A quoted command may span lines,
 * so the sentence ends at the first newline that is not between backticks. */
export function splitFinding(text: string): [sentence: string, output: string] {
  let quoted = false;
  for (let i = 0; i < text.length; i++) {
    if (text[i] === "`") quoted = !quoted;
    else if (text[i] === "\n" && !quoted) return [text.slice(0, i), text.slice(i + 1)];
  }
  return [text, ""];
}
