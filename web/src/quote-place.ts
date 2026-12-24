// SPDX-License-Identifier: AGPL-3.0-only
// Where a quotation is in its original file. The stored text was cleaned when it was read (spaces, line ends), so the
// comparison ignores white space; the result points into the file as it is.
export type Place = { quote: string; label: string; page?: number };
export type TextItem = { str: string; transform: number[]; width: number; height: number };
export type Box = { left: number; bottom: number; width: number; height: number };
type Range = { start: number; end: number };

const LEAST = 12;  // characters without spaces: a shorter line is found anywhere

/** The characters that are not white space, and where each one stands. */
function squeezed(text: string): { text: string; at: number[] } {
  const at: number[] = [];
  let kept = "";
  for (let index = 0; index < text.length; index += 1) {
    if (/\s/.test(text[index])) continue;
    kept += text[index];
    at.push(index);
  }
  return { text: kept, at };
}

/** The whole quotation, or else every line of it that can be found, in the order of the text. */
export function findQuote(text: string, quote: string): Range[] {
  const whole = squeezed(text);
  const range = (part: string, from: number): Range | null => {
    const start = part ? whole.text.indexOf(part, from) : -1;
    return start < 0 ? null : { start: whole.at[start], end: whole.at[start + part.length - 1] + 1 };
  };
  const all = range(squeezed(quote).text, 0);
  if (all) return [all];
  return quote.split(/\n/).map((line) => squeezed(line).text).filter((line) => line.length >= LEAST).flatMap((line) => range(line, 0) ?? [])
    .sort((a, b) => a.start - b.start).filter((item, index, items) => index === 0 || item.start >= items[index - 1].end);
}

/** A part of the text around the first mark, cut into marked and unmarked pieces. */
export function markedPieces(text: string, ranges: readonly Range[], most: number): { text: string; marked: boolean }[] {
  const from = Math.max(0, (ranges[0]?.start ?? 0) - Math.floor(most / 2));
  const to = Math.min(text.length, from + most);
  const pieces: { text: string; marked: boolean }[] = [];
  let at = from;
  for (const { start, end } of ranges) {
    if (start >= to) break;
    pieces.push({ text: text.slice(at, start), marked: false }, { text: text.slice(start, Math.min(end, to)), marked: true });
    at = Math.min(end, to);
  }
  return [...pieces, { text: text.slice(at, to), marked: false }].filter((piece) => piece.text);
}

/** The areas of a PDF page (in its own units) under the quotation. */
export function quoteBoxes(items: readonly TextItem[], quote: string): Box[] {
  const starts: number[] = [];
  let text = "";
  for (const item of items) { starts.push(text.length); text += `${item.str}\n`; }
  const ranges = findQuote(text, quote);
  return items.flatMap((item, index) => ranges.flatMap(({ start, end }) => {
    const [from, to] = [Math.max(start - starts[index], 0), Math.min(end - starts[index], item.str.length)];
    if (from >= to || !item.str.trim()) return [];
    const each = item.width / item.str.length;
    const height = item.height || Math.hypot(item.transform[2], item.transform[3]);
    return [{ left: item.transform[4] + from * each, bottom: item.transform[5] - height * 0.2, width: (to - from) * each, height: height * 1.2 }];
  }));
}
