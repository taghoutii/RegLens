/**
 * The answer text as blocks to display: paragraphs and lists, with bold text, citation
 * chips and masked personal data. The text is data, never HTML.
 *
 * Citation markers are read like the API reads them: `[S1]`, but also `[S1, Art. 33(3)]`,
 * `[S1(2)(a)]` and `[S1, S2]`, which the model writes in about one marker out of three.
 */

export type Inline =
  | { type: "text"; text: string }
  | { type: "bold" | "italic"; children: Inline[] }
  | { type: "cite"; label: string; pinpoint: string } // pinpoint: "Art. 33(3)" or ""
  | { type: "masked"; entity: string }; // "PERSON"

interface ListItem {
  content: Inline[];
  children: ListBlock[];
}
export interface ListBlock {
  type: "list";
  ordered: boolean;
  start: number;
  items: ListItem[];
}
export type Block = { type: "paragraph"; content: Inline[] } | ListBlock;

// "<<EMAIL_ADDRESS>>": the incident log writes addresses between angle brackets.
const INLINE =
  /\*\*(.+?)\*\*|\[(S\d+[^\]]*)\]|<{1,2}([A-Z][A-Z_]+)>{1,2}|(?<![*\w])\*([^*\s](?:[^*]*[^*\s])?)\*(?![*\w])/g;

/** `labels`: the labels of the sources received; a marker naming no source stays text. */
export function parseInline(text: string, labels: ReadonlySet<string>): Inline[] {
  const out: Inline[] = [];
  const push = (t: string) => {
    if (t) out.push({ type: "text", text: t });
  };
  let end = 0;
  for (const m of text.matchAll(INLINE)) {
    push(text.slice(end, m.index));
    end = m.index + m[0].length;
    if (m[1] !== undefined) out.push({ type: "bold", children: parseInline(m[1], labels) });
    else if (m[4] !== undefined) out.push({ type: "italic", children: parseInline(m[4], labels) });
    else if (m[2] !== undefined) {
      const cites = parseMarker(m[2]);
      if (cites.every((c) => labels.has(c.label))) out.push(...cites);
      else push(m[0]);
    } else out.push({ type: "masked", entity: m[3] ?? "" });
  }
  push(text.slice(end));
  return out;
}

/** "S1, Art. 5; S2" -> S1 with pinpoint "Art. 5", then S2. */
function parseMarker(inside: string): Extract<Inline, { type: "cite" }>[] {
  return [...inside.matchAll(/\b(S\d+)\b(.*?)(?=\bS\d+\b|$)/g)].map((m) => ({
    type: "cite",
    label: m[1] ?? "",
    pinpoint: (m[2] ?? "").replace(/^[\s,;:]+|(?:[\s,;&]|\band\b|\bet\b)+$/g, ""),
  }));
}

/** Text of the corpus: masked placeholders, and the bold labels of the policy headers. */
export function parsePassage(text: string): Inline[] {
  const out: Inline[] = [];
  let end = 0;
  for (const m of text.matchAll(/\*\*(.+?)\*\*|<{1,2}([A-Z][A-Z_]+)>{1,2}/g)) {
    if (m.index > end) out.push({ type: "text", text: text.slice(end, m.index) });
    end = m.index + m[0].length;
    if (m[1] !== undefined) out.push({ type: "bold", children: parsePassage(m[1]) });
    else out.push({ type: "masked", entity: m[2] ?? "" });
  }
  if (end < text.length) out.push({ type: "text", text: text.slice(end) });
  return out;
}

const ITEM = /^(\s*)(?:[-*•]|(\d+)[.)])\s+(.*)$/;
// A cited sentence ends: "... [S1]. Next". Each cited sentence gets its own paragraph.
const AFTER_CITATION = /(?<=\[S\d[^\]]*\]\s?\.)\s+(?=\p{Lu})/u;
// The model writes "a rule [S1]."; the chips are shown after the full stop: "a rule. [S1]".
const FINAL_MARKERS = /\s*((?:\[S\d[^\]]*\]\s?)+)\.$/;
const stopFirst = (sentence: string) => sentence.replace(FINAL_MARKERS, ". $1");

export function parseAnswer(text: string, labels: ReadonlySet<string>): Block[] {
  const blocks: Block[] = [];
  for (const line of text.split(/\r?\n/)) {
    if (!line.trim()) continue;
    const [, indent, number, item] = ITEM.exec(line) ?? [];
    if (item === undefined) {
      for (const sentence of line.trim().split(AFTER_CITATION))
        blocks.push({ type: "paragraph", content: parseInline(stopFirst(sentence), labels) });
      continue;
    }
    const last = blocks.at(-1);
    const parent = last?.type === "list" && indent !== "" ? last.items.at(-1) : undefined;
    addItem(parent ? parent.children : blocks, number, parseInline(stopFirst(item.trimEnd()), labels));
  }
  return blocks;
}

function addItem(blocks: Block[], number: string | undefined, content: Inline[]): void {
  const ordered = number !== undefined;
  const last = blocks.at(-1);
  const item: ListItem = { content, children: [] };
  if (last?.type === "list" && last.ordered === ordered) last.items.push(item);
  else blocks.push({ type: "list", ordered, start: Number(number ?? 1), items: [item] });
}

/** The labels an answer cites, each once. */
export function citedLabels(text: string, labels: ReadonlySet<string>): Set<string> {
  const markers = [...text.matchAll(/\[(S\d+[^\]]*)\]/g)].flatMap((m) => parseMarker(m[1] ?? ""));
  return new Set(markers.map((c) => c.label).filter((l) => labels.has(l)));
}
