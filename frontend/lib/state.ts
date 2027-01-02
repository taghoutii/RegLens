/** What the answer area shows, moved forward by the events of the API. */

import { errorText, type Texts } from "./i18n";
import type { AggregationData, AskEvent, DoneData, Language, SourceItem, Stage } from "./types";

interface Asked {
  question: string;
  language: Language;
}

// Set only on the counting route, where it carries the answer's evidence in place of
// `sources`, which the API then sends empty.
type Counted = { aggregation?: AggregationData };

export type View =
  | { phase: "empty" }
  | ({ phase: "working"; stage: Stage; sources: SourceItem[]; text: string } & Counted & Asked)
  | ({ phase: "answered" | "refused"; sources: SourceItem[]; text: string; done: DoneData } &
      Counted &
      Asked)
  | ({ phase: "error"; message: string } & Asked);

type Action = { type: "ask"; asked: Asked } | { type: "reset" } | { type: "event"; event: AskEvent };

export const EMPTY: View = { phase: "empty" };

/**
 * `sources`, `answer` and `done` arrive together, a few milliseconds apart, once the
 * answer is checked. They are shown together on `done`, because only `done.refused_by`
 * says whether the text is an answer or a refusal.
 */
export function reduce(view: View, action: Action): View {
  if (action.type === "reset") return EMPTY;
  if (action.type === "ask")
    return { phase: "working", stage: "retrieve", sources: [], text: "", ...action.asked };
  if (view.phase !== "working") return view; // a late event of an abandoned question
  const { event, data } = action.event;
  const { question, language, sources, text, aggregation } = view;
  switch (event) {
    case "status":
      return { ...view, stage: data.stage };
    case "sources":
      return { ...view, sources: data.sources };
    case "aggregation":
      return { ...view, aggregation: data };
    case "answer":
      return { ...view, text: text + data.text };
    case "error":
      return { phase: "error", question, language, message: data.message };
    case "done": {
      const phase = data.refused_by === null ? "answered" : "refused";
      return { phase, question, language, sources, text, done: data, aggregation };
    }
    default:
      return view; // an event this version does not know
  }
}

/** The sentence read out by screen readers when the state changes. */
export function announcement(view: View, t: Texts): string {
  switch (view.phase) {
    case "empty":
      return "";
    case "working":
      return view.stage === "retrieve" ? t.searching : t.writing;
    case "answered":
      return t.answerReady(view.sources.length);
    case "refused":
      return `${t.refused}. ${view.text}`;
    case "error":
      return `${t.failed}. ${errorText(view.message, t)}`;
  }
}
