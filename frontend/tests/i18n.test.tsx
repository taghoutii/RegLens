import type { ReactElement } from "react";
import { renderToStaticMarkup } from "react-dom/server";
import { describe, expect, it } from "vitest";
import { Answer } from "@/components/Answer";
import { Empty } from "@/components/Empty";
import { ErrorState } from "@/components/ErrorState";
import { Header } from "@/components/Header";
import { QuestionForm } from "@/components/QuestionForm";
import { Refusal } from "@/components/Refusal";
import { Sources } from "@/components/Sources";
import { Thread } from "@/components/Thread";
import { Working } from "@/components/Working";
import { EXAMPLES } from "@/lib/examples";
import { errorText, TEXTS, TextsProvider } from "@/lib/i18n";
import type { DoneData, SourceItem } from "@/lib/types";

const { en, fr } = TEXTS;
// Some texts take a count, others look a name up in a table (a record field, a kind of
// record). Probing with numbers alone would reach only the table's fallback, which returns
// the name unchanged and so reads as untranslated in both languages. Every text is probed
// with each shape and the results joined, so one translated branch is enough to tell the two
// dictionaries apart.
// Some texts take a count, others look a name up in a table (a record field, a kind of
// record). Probing with numbers alone would reach only the table's fallback, which returns
// the name unchanged and so reads as untranslated in both languages. Every text is probed
// with each shape and the results joined, so one translated branch is enough to tell the two
// dictionaries apart. A text that cannot take a shape (`seconds` wants a number) throws for
// it and contributes nothing, which is why the probes are joined rather than taken one by
// one: the shapes it does accept still speak for it.
const ARGUMENTS: unknown[][] = [[2, 5], ["severity", 5], ["provider", 5]];

const sample = (value: unknown): string => {
  if (typeof value !== "function") return String(value);
  const fn = value as (...args: unknown[]) => unknown;
  return ARGUMENTS.map((args) => {
    try {
      return String(fn(...args));
    } catch {
      return "";
    }
  }).join(" | ");
};

describe("dictionary", () => {
  it("has every key in both languages, none empty", () => {
    expect(Object.keys(fr).sort()).toEqual(Object.keys(en).sort());
    for (const texts of [en, fr])
      for (const [key, value] of Object.entries(texts)) expect(sample(value).trim(), key).not.toBe("");
  });

  it("translates every text, except the words that are the same", () => {
    const same = Object.keys(en).filter(
      (key) => sample(en[key as keyof typeof en]) === sample(fr[key as keyof typeof fr]),
    );
    expect(same.sort()).toEqual(["cache", "question", "sources"]);
  });

  it("offers three examples in each language", () => {
    expect([EXAMPLES.en.length, EXAMPLES.fr.length]).toEqual([3, 3]);
  });

  it("agrees in number in French", () => {
    expect([fr.cited(1, 4), fr.cited(3, 4)]).toEqual(["1 sur 4 citée", "3 sur 4 citées"]);
    expect([0, 1, 2].map(fr.masked)).toEqual(["Aucune trouvée", "1 masquée", "2 masquées"]);
  });
});

describe("errorText", () => {
  it("translates each message of the API", () => {
    const api = [ // docs/api_contract.md
      "The language model could not be reached.",
      "The service has reached its spending limit.",
      "Internal error.",
      "No answer within 120 s. Try again later.",
    ];
    for (const message of api) {
      expect(errorText(message, en)).toBe(message);
      expect(errorText(message, fr)).not.toBe(message);
    }
    expect(errorText(api[3] ?? "", fr)).toContain("120");
  });

  it("shows an unknown message as received", () => {
    expect(errorText("Something new.", fr)).toBe("Something new.");
  });
});

describe("the interface in French", () => {
  const nothing = () => undefined;
  const asked = { question: "Q", language: "fr" } as const;
  const done: DoneData = {
    refused_by: null, grounded: true, pii_masked: {}, cache: "miss", latency_ms: { mask: 10, generate: 1300, total: 17000 },
  };
  const source: SourceItem = {
    label: "S1", id: "psd2#rct-15", title: "PSD2, Recital 15 (excerpt)", ref: "PSD2, Recital 15", text: "<PERSON>", excerpt: true,
  };
  const answer = { ...asked, text: "R [S1].", sources: [source], done, picked: null, onPick: nothing };
  const screens: [string, ReactElement][] = [
    ["header", <Header key="h" ready language="fr" onLanguage={nothing} onNew={nothing} inConversation={false} />],
    ["header, service down", <Header key="d" ready={false} language="fr" onLanguage={nothing} onNew={nothing} inConversation />],
    ["question box", <QuestionForm key="q" busy={false} inputRef={{ current: null }} followUp={false} onAsk={nothing} />],
    ["follow-up box", <QuestionForm key="f" busy={false} inputRef={{ current: null }} followUp onAsk={nothing} />],
    ["thread", <Thread key="t" turns={[{ question: "Q\u00a0?", answer: "R [S1]." }]} />],
    ["empty", <Empty key="e" examples={[]} onExample={nothing} />],
    ["working", <Working key="w" {...asked} stage="generate" />],
    ["answer", <Answer key="a" {...answer} />],
    ["cached answer", <Answer key="c" {...answer} done={{ ...done, cache: "hit" }} />],
    ["refusal by the model", <Refusal key="m" {...answer} done={{ ...done, refused_by: "model" }} />],
    ["refusal by the check", <Refusal key="g" {...answer} done={{ ...done, refused_by: "guard" }} />],
    ["error", <ErrorState key="r" {...asked} message="Internal error." onRetry={nothing} />],
    ["sources", <Sources key="s" sources={[source]} picked={null} onPick={nothing} />],
  ];
  const english = Object.entries(en)
    .filter(([key, value]) => typeof value === "string" && value !== fr[key as keyof typeof fr])
    .map(([, value]) => value as string);

  it.each(screens)("%s: no English text left", (_, screen) => {
    const html = renderToStaticMarkup(<TextsProvider value={fr}>{screen}</TextsProvider>);
    // each text between tags, and each attribute that is read out or shown
    const shown = [...html.matchAll(/>([^<]+)<|(?:aria-label|placeholder)="([^"]+)"/g)].map((m) =>
      (m[1] ?? m[2] ?? "").replaceAll("&#x27;", "'").trim(),
    );
    expect(shown.filter((text) => english.some((e) => text === e || (e.length > 12 && text.includes(e))))).toEqual([]);
    expect(html).not.toContain("Recital");
  });

  it("names the cache in the footer only on a hit", () => {
    const html = (cache: DoneData["cache"]) =>
      renderToStaticMarkup(
        <TextsProvider value={fr}>
          <Answer {...answer} done={{ ...done, cache }} />
        </TextsProvider>,
      );
    expect(html("hit")).toContain(fr.fromCache);
    for (const cache of ["miss", "off"] as const) expect(html(cache)).not.toContain(fr.cache);
  });

  it("says in the badge what the check covers, only when it passed", () => {
    const html = (grounded: boolean | null) =>
      renderToStaticMarkup(
        <TextsProvider value={fr}>
          <Answer {...answer} done={{ ...done, grounded }} />
        </TextsProvider>,
      );
    expect(html(true)).toContain("Chiffres et références vérifiés");
    expect(html(null)).not.toContain(fr.grounded);
    expect(en.grounded).toBe("Figures and references checked");
  });
});
