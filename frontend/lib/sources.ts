/** How a source card reads: its kind, heading, reference and passage. */

import { sourceName, type Texts } from "./i18n";
import type { SourceItem } from "./types";

interface Card {
  kind: "regulation" | "policy" | "record"; // named by the texts of the interface
  heading: string;
  ref: string | null; // null when the heading already is the reference
  passage: string;
}

/**
 * Articles and annexes start with a context line, "DORA — Article 19 — <title>", which
 * gives the heading; recitals have none and show their reference.
 */
export function card(source: SourceItem, t: Texts): Card {
  const doc = source.id.split("#", 1)[0] ?? "";
  const title = sourceName(source.title.replace(/ \(excerpt\)$/, ""), t);
  const ref = sourceName(source.ref, t);
  const [first = "", ...rest] = source.text.split("\n");
  if (doc === "incident_log" || doc === "register")
    return { kind: "record", heading: title, ref: null, passage: source.text };
  if (doc.startsWith("POL-")) {
    const heading = title.replace(/^.*? — (?:\d+\. )?/, "");
    // the policy's name and unit stay; the section heading is already the card's heading
    const passage = [first, ...rest.filter((line, i) => i > 0 || !line.endsWith(heading))];
    return { kind: "policy", heading, ref, passage: passage.join("\n") };
  }
  const [, unit, ...name] = first.split(" — ");
  if (!/#(art|anx)-/.test(source.id) || name.length === 0)
    return { kind: "regulation", heading: ref, ref: null, passage: source.text };
  const heading = name.join(" — ");
  const body = rest[0] === `${unit} — ${heading}` ? rest.slice(1) : rest;
  return { kind: "regulation", heading, ref, passage: body.join("\n") };
}
