/** The footer of an answer, from `done`. */

import type { Texts } from "./i18n";
import type { DoneData } from "./types";

/** "10 ms" below a tenth of a second, "0.4 s" above. */
export function formatMs(ms: number, t: Texts): string {
  if (ms >= 100) return t.seconds(ms / 1000);
  return ms < 1 ? "<1 ms" : `${Math.round(ms)} ms`;
}

export function personalData({ pii_masked }: DoneData, t: Texts): string {
  return t.masked(Object.values(pii_masked).reduce((a, b) => a + b, 0));
}
