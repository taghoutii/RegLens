/** What a count shows: the query it ran, not passages it did not read. */

import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Answer } from "@/components/Answer";
import { Counted } from "@/components/Counted";
import { TEXTS, TextsProvider } from "@/lib/i18n";
import type { AggregationData, DoneData, Language } from "@/lib/types";

const { en, fr } = TEXTS;

const aggregation: AggregationData = {
  record: "incident",
  count: 35,
  criteria: { classification: "major", late_initial: true },
  matched: ["INC-0001", "INC-0004", "INC-0010"],
  total_rows: 200,
};

const done: DoneData = {
  refused_by: null,
  grounded: true,
  pii_masked: {},
  cache: "off",
  latency_ms: { total: 42 },
  route: "aggregation",
};

const render = (node: React.ReactElement, texts = en): string =>
  renderToStaticMarkup(<TextsProvider value={texts}>{node}</TextsProvider>);

describe("Counted", () => {
  it("states the count, and what it counted out of", () => {
    const html = render(<Counted aggregation={aggregation} />);
    expect(html).toContain(">35<");
    expect(html).toContain("35 of 200");
    expect(html).toContain("incidents");
  });

  it("spells out the criteria, which is what a reader has to check", () => {
    const html = render(<Counted aggregation={aggregation} />);
    expect(html).toContain("classification");
    expect(html).toContain("major");
    // A boolean reads as a word, not as "true"
    expect(html).toContain("reported late");
    expect(html).toContain("yes");
    expect(html).not.toContain("true");
  });

  it("lists every matching record, so the number can be recomputed by hand", () => {
    const html = render(<Counted aggregation={aggregation} />);
    for (const id of aggregation.matched) expect(html).toContain(id);
    expect(html).toContain("(3)");
  });

  it("says so when a count has no criteria", () => {
    const html = render(<Counted aggregation={{ ...aggregation, criteria: {} }} />);
    expect(html).toContain(en.noCriteria);
  });

  it("shows no list when nothing matched", () => {
    const html = render(<Counted aggregation={{ ...aggregation, count: 0, matched: [] }} />);
    expect(html).not.toContain(en.matched);
    expect(html).toContain(">0<");
  });

  it("is translated", () => {
    const html = render(<Counted aggregation={aggregation} />, fr);
    expect(html).toContain("Ce qui a été compté");
    expect(html).toContain("notifié en retard");
    expect(html).toContain("oui");
  });

  it("names an unknown field rather than hiding it", () => {
    /* A field added to the API before this build knows about it still has to appear. */
    const html = render(
      <Counted aggregation={{ ...aggregation, criteria: { brand_new_field: "x" } }} />,
    );
    expect(html).toContain("brand_new_field");
  });
});

describe("the answer footer", () => {
  const answer = (extra: { aggregation?: AggregationData }, language: Language = "en") =>
    render(
      <Answer
        question="How many incidents were major?"
        language={language}
        text="35 of 200 incidents match."
        sources={[]}
        done={done}
        picked={null}
        onPick={() => {}}
        {...extra}
      />,
      language === "fr" ? fr : en,
    );

  it("reports what was counted instead of the sources it never read", () => {
    const html = answer({ aggregation });
    expect(html).toContain(en.countedRows);
    expect(html).toContain("35 of 200");
    // "0 of 0 cited" would be true and misleading on a route that reads no passages.
    expect(html).not.toContain(en.sourcesUsed);
    expect(html).not.toContain(en.cited(0, 0));
  });

  it("keeps the sources line on the retrieval route", () => {
    const html = answer({});
    expect(html).toContain(en.sourcesUsed);
    expect(html).not.toContain(en.countedRows);
  });
});
