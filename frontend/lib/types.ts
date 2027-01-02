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
  // Which path answered. null when the API runs without a router, so an older API keeps
  // working against this client.
  route?: "retrieval" | "aggregation" | null;
}

/**
 * A counting question, answered from the records rather than from passages.
 *
 * An exact count cannot be evidenced the way a quoted passage is: 47 matching incidents do
 * not fit in five source slots. The evidence is the query instead - what it resolved to, what
 * matched, and what it ran over - so this is shown where the sources usually are.
 */
export interface AggregationData {
  record: "incident" | "provider" | "policy";
  count: number;
  // Field -> value, as the question resolved. A surprising count is usually a different
  // question than the reader meant, and this is what shows which one was asked.
  criteria: Record<string, string | boolean>;
  matched: string[]; // every matching id, not a sample: the count can be recomputed by hand
  total_rows: number;
}

export type AskEvent =
  | { event: "status"; data: { stage: Stage } }
  | { event: "sources"; data: { sources: SourceItem[] } }
  | { event: "aggregation"; data: AggregationData }
  | { event: "answer"; data: { text: string } }
  | { event: "done"; data: DoneData }
  | { event: "error"; data: { message: string } };
