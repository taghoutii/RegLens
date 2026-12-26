import { describe, expect, it } from "vitest";
import { TEXTS } from "@/lib/i18n";
import { announcement, EMPTY, reduce, type View } from "@/lib/state";
import type { AskEvent, DoneData, SourceItem } from "@/lib/types";

const asked = { question: "When?", language: "en" as const };
const source: SourceItem = {
  label: "S1", id: "dora#art-19", title: "DORA, Art. 19", ref: "DORA, Art. 19", text: "t", excerpt: false,
};
const done: DoneData = { refused_by: null, grounded: true, pii_masked: {}, cache: "miss", latency_ms: {} };
const run = (events: AskEvent[], from: View = EMPTY): View =>
  events.reduce<View>((v, event) => reduce(v, { type: "event", event }), reduce(from, { type: "ask", asked }));
const checked: AskEvent[] = [
  { event: "status", data: { stage: "generate" } },
  { event: "sources", data: { sources: [source] } },
  { event: "answer", data: { text: "Within " } },
  { event: "answer", data: { text: "4 hours [S1]." } },
];

describe("reduce", () => {
  it("follows the status events", () => {
    expect(run([])).toMatchObject({ phase: "working", stage: "retrieve" });
    expect(run(checked.slice(0, 1))).toMatchObject({ phase: "working", stage: "generate" });
  });

  it("shows the joined answer with its sources on done", () => {
    expect(run(checked).phase).toBe("working");
    expect(run([...checked, { event: "done", data: done }])).toMatchObject({
      phase: "answered", text: "Within 4 hours [S1].", sources: [source], done,
    });
  });

  it.each(["model", "guard"] as const)("reads a refusal from done.refused_by (%s)", (refused_by) => {
    const view = run([...checked, { event: "done", data: { ...done, refused_by } }]);
    expect(view).toMatchObject({ phase: "refused", sources: [source] });
  });

  it("drops a partial answer on an error, and keeps the question for a retry", () => {
    const view = run([...checked, { event: "error", data: { message: "Internal error." } }]);
    expect(view).toEqual({ phase: "error", message: "Internal error.", ...asked });
  });

  it("returns to empty and ignores late events", () => {
    const view = reduce(run(checked), { type: "reset" });
    expect(view).toEqual(EMPTY);
    expect(reduce(view, { type: "event", event: { event: "done", data: done } })).toEqual(EMPTY);
  });

  it("announces each change", () => {
    const seen = [run([]), run(checked), run([...checked, { event: "done", data: done }])].map((v) => announcement(v, TEXTS.en));
    expect(new Set(seen).size).toBe(3);
  });
});
