import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { AnswerText } from "@/components/AnswerText";
import { Sources } from "@/components/Sources";
import type { SourceItem } from "@/lib/types";

const source: SourceItem = {
  label: "S1",
  id: "POL-005#s3",
  title: "POL-005 — 3. Reporting",
  ref: "POL-005, section 3",
  text: "ICT Policy — Payments\n3. Reporting\nCall <PERSON> or write to <EMAIL_ADDRESS>.",
  excerpt: true,
};

describe("rendered text", () => {
  it("shows masked data as tags in the answer, never in angle brackets", () => {
    const html = renderToStaticMarkup(
      <AnswerText text="**<PERSON>** reported it [S1]." sources={[source]} picked={null} onPick={() => {}} />,
    );
    expect(html).toContain("name masked");
    expect(html).not.toMatch(/PERSON|&lt;/);
    expect(html).toContain('aria-label="Show source S1"');
  });

  it("shows masked data as tags in a passage, never in angle brackets", () => {
    const html = renderToStaticMarkup(<Sources sources={[source]} picked="S1" onPick={() => {}} />);
    expect(html).toContain("name masked");
    expect(html).toContain("email masked");
    expect(html).not.toMatch(/PERSON|EMAIL_ADDRESS|&lt;/);
    expect(html).toContain("Excerpt");
    expect(html).toContain('aria-pressed="true"');
  });

  it("never turns the answer into HTML", () => {
    const html = renderToStaticMarkup(
      <AnswerText text="<img src=x onerror=alert(1)>" sources={[]} picked={null} onPick={() => {}} />,
    );
    expect(html).not.toContain("<img");
  });
});
