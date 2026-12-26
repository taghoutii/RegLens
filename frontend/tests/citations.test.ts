import { describe, expect, it } from "vitest";
import { citedLabels, parseAnswer, parseInline, parsePassage } from "@/lib/citations";
import { maskedLabel, TEXTS } from "@/lib/i18n";

const LABELS = new Set(["S1", "S2", "S3"]);
const inline = (text: string) => parseInline(text, LABELS);
const cite = (label: string, pinpoint = "") => ({ type: "cite", label, pinpoint });
const text = (t: string) => ({ type: "text", text: t });

describe("citation markers", () => {
  it.each([
    ["[S1]", [cite("S1")]],
    ["[S1][S2]", [cite("S1"), cite("S2")]],
    ["[S1, S2]", [cite("S1"), cite("S2")]],
    ["[S1, Art. 33(4)(5)]", [cite("S1", "Art. 33(4)(5)")]],
    ["[S1, AI Act, Art. 19(1)]", [cite("S1", "AI Act, Art. 19(1)")]],
    ["[S1(2)(a)]", [cite("S1", "(2)(a)")]],
    ["[S1, Art. 5; S2, Art. 6(1)]", [cite("S1", "Art. 5"), cite("S2", "Art. 6(1)")]],
    ["[S1 and S2]", [cite("S1"), cite("S2")]],
  ])("reads %s", (marker, expected) => {
    expect(inline(marker)).toEqual(expected);
  });

  it("keeps the text around a marker", () => {
    expect(inline("Within 4 hours [S1].")).toEqual([
      text("Within 4 hours "),
      cite("S1"),
      text("."),
    ]);
  });

  it("leaves a marker that names no received source as text", () => {
    expect(inline("[S9]")).toEqual([text("[S9]")]);
    expect(inline("[POL-004, 3]")).toEqual([text("[POL-004, 3]")]);
  });

  it("reads a marker inside bold text", () => {
    expect(inline("**late [S2]**")).toEqual([
      { type: "bold", children: [text("late "), cite("S2")] },
    ]);
  });

  it("reads italics, but not a multiplication or a lone star", () => {
    expect(inline("on *payments-gateway* now")).toEqual([
      text("on "),
      { type: "italic", children: [text("payments-gateway")] },
      text(" now"),
    ]);
    expect(inline("2 * 3 * 4, 2*3*4 and a*")).toEqual([text("2 * 3 * 4, 2*3*4 and a*")]);
  });

  it("counts each cited source once", () => {
    expect(citedLabels("a [S1] b [S1, Art. 5] c [S1, S3] d [S9]", LABELS)).toEqual(
      new Set(["S1", "S3"]),
    );
    expect(citedLabels("nothing cited", LABELS).size).toBe(0);
  });
});

describe("masked personal data", () => {
  it.each([
    ["<PERSON>", "name masked"],
    ["<EMAIL_ADDRESS>", "email masked"],
    ["<PHONE_NUMBER>", "phone masked"],
    ["<IBAN_CODE>", "IBAN masked"],
    ["<API_KEY>", "key masked"],
    ["<SOMETHING_NEW>", "data masked"],
  ])("turns %s into a tag, in answers and in passages", (placeholder, label) => {
    const entity = placeholder.slice(1, -1);
    const expected = [text("Owner: "), { type: "masked", entity }, text(", BU-PAY")];
    expect(maskedLabel(entity, TEXTS.en)).toBe(label);
    expect(inline(`Owner: ${placeholder}, BU-PAY`)).toEqual(expected);
    expect(parsePassage(`Owner: ${placeholder}, BU-PAY`)).toEqual(expected);
  });

  it("removes the brackets the log puts around an address", () => {
    const expected = [
      { type: "masked", entity: "PERSON" },
      text(" "),
      { type: "masked", entity: "EMAIL_ADDRESS" },
      text(" acknowledged"),
    ];
    expect(parsePassage("<PERSON> <<EMAIL_ADDRESS>> acknowledged")).toEqual(expected);
    expect(inline("<PERSON> <<EMAIL_ADDRESS>> acknowledged")).toEqual(expected);
  });

  it("reads the bold labels of a policy header", () => {
    expect(parsePassage("**Version:** 2.3 · **Owner: <PERSON>**")).toEqual([
      { type: "bold", children: [text("Version:")] },
      text(" 2.3 · "),
      { type: "bold", children: [text("Owner: "), { type: "masked", entity: "PERSON" }] },
    ]);
  });

  it("leaves other angle brackets alone", () => {
    expect(parsePassage("a < b and c > d")).toEqual([text("a < b and c > d")]);
  });
});

describe("answer blocks", () => {
  const blocks = (t: string) => parseAnswer(t, LABELS);

  it("gives each line and each cited sentence its own paragraph", () => {
    const out = blocks("One rule [S1]. Another rule [S2, Art. 5(1)]. A comment. Same one.\n\nLast.");
    expect(out.map((b) => b.type)).toEqual(Array(4).fill("paragraph"));
  });

  it("shows the final chips after the full stop, and leaves the others in place", () => {
    expect(blocks("Late [S1], not compliant [S2][S3, Art. 5].")).toEqual([
      {
        type: "paragraph",
        content: [
          text("Late "),
          cite("S1"),
          text(", not compliant. "),
          cite("S2"),
          cite("S3", "Art. 5"),
        ],
      },
    ]);
  });

  it("does not cut at the dots of a reference", () => {
    expect(blocks("Under RTS 2025/301, Art. 5 the entity reports. It then waits [S1].")).toHaveLength(1);
  });

  it("reads bullets, nested bullets and numbers", () => {
    expect(blocks("Rules:\n1. First [S1]\n   - detail\n\n2. Second")).toEqual([
      { type: "paragraph", content: [text("Rules:")] },
      {
        type: "list",
        ordered: true,
        start: 1,
        items: [
          {
            content: [text("First "), cite("S1")],
            children: [
              {
                type: "list",
                ordered: false,
                start: 1,
                items: [{ content: [text("detail")], children: [] }],
              },
            ],
          },
          { content: [text("Second")], children: [] },
        ],
      },
    ]);
  });
});
