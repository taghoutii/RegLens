/** The API contract (docs/api_contract.md), as TypeScript types. */

export type Language = "en" | "fr";
export type Stage = "retrieve" | "generate";

export interface SourceItem {
  label: string; // "S1" ... "S5", as cited in the answer
  id: string; // parent unit: "dora#art-19", "incident_log#INC-0010"
  title: string;
  ref: string; // "DORA, Art. 19", "INC-0010", "POL-005, section 3"
  text: string; // the passage, as the generator read it
  excerpt: boolean;
}

/** An earlier turn of the conversation, as the API receives it. */
export interface Turn {
  question: string;
  answer: string;
}

export interface DoneData {
  refused_by: "model" | "guard" | null;
  grounded: boolean | null;
  pii_masked: Record<string, number>;
  cache: "hit" | "miss" | "off";
  latency_ms: Record<string, number>;
}

export type AskEvent =
  | { event: "status"; data: { stage: Stage } }
  | { event: "sources"; data: { sources: SourceItem[] } }
  | { event: "answer"; data: { text: string } }
  | { event: "done"; data: DoneData }
  | { event: "error"; data: { message: string } };
