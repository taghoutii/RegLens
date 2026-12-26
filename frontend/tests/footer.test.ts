import { describe, expect, it } from "vitest";
import { formatMs, personalData } from "@/lib/footer";
import { TEXTS } from "@/lib/i18n";
import type { DoneData } from "@/lib/types";

const { en, fr } = TEXTS;
const done: DoneData = { refused_by: null, grounded: true, pii_masked: {}, cache: "miss", latency_ms: {} };

describe("footer", () => {
  it("formats short and long times", () => {
    expect([0.4, 10.3, 414, 16985.2].map((ms) => formatMs(ms, en))).toEqual(["<1 ms", "10 ms", "0.4 s", "17.0 s"]);
    expect(formatMs(16985.2, fr)).toBe("17,0\u00a0s");
  });

  it("counts the masked personal data", () => {
    expect(personalData(done, en)).toBe("None found");
    expect(personalData({ ...done, pii_masked: { PERSON: 2, API_KEY: 1 } }, en)).toBe("3 masked");
  });
});
