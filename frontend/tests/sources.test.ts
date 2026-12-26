import { describe, expect, it } from "vitest";
import { TEXTS } from "@/lib/i18n";
import { card } from "@/lib/sources";

const { en, fr } = TEXTS;
const base = { label: "S1", excerpt: false };

describe("card", () => {
  it("takes an article's heading from the context line, written once", () => {
    const text = "AMLR — Article 11 — Compliance functions\nArticle 11 — Compliance functions\n1. Obliged";
    expect(card({ ...base, id: "amlr#art-11", title: "AMLR, Art. 11", ref: "AMLR, Art. 11", text }, en)).toEqual({
      kind: "regulation", heading: "Compliance functions", ref: "AMLR, Art. 11", passage: "1. Obliged",
    });
  });

  it("shows the reference of a recital, which has no heading, even with dashes in it", () => {
    const text = "(15) La directive — exclut — certaines opérations";
    expect(card({ ...base, id: "psd2#rct-15", title: "PSD2, Recital 15", ref: "PSD2, Recital 15", text }, en)).toEqual({
      kind: "regulation", heading: "PSD2, Recital 15", ref: null, passage: text,
    });
  });

  it("names a policy section and keeps the policy's name in the passage", () => {
    const text = "Safeguarding Policy — Lending\n2. Segregation of funds\nFunds are kept apart.";
    expect(
      card({ ...base, id: "POL-057#s2", title: "POL-057 — 2. Segregation of funds (excerpt)", ref: "POL-057, section 2", text }, en),
    ).toEqual({
      kind: "policy", heading: "Segregation of funds", ref: "POL-057, section 2",
      passage: "Safeguarding Policy — Lending\nFunds are kept apart.",
    });
  });

  it("shows an incident as an internal record", () => {
    const c = card({ ...base, id: "incident_log#INC-0010", title: "Incident log — INC-0010", ref: "INC-0010", text: "x" }, en);
    expect(c).toMatchObject({ kind: "record", heading: "Incident log — INC-0010", ref: null });
  });

  it("translates the words the API writes in English", () => {
    const names = [
      card({ ...base, id: "psd2#rct-15", title: "PSD2, Recital 15", ref: "PSD2, Recital 15", text: "x" }, fr).heading,
      card({ ...base, id: "amlr#anx-III", title: "AMLR, Annex III", ref: "AMLR, Annex III", text: "AMLR — Annexe III — Facteurs" }, fr).ref,
      card({ ...base, id: "incident_log#INC-0010", title: "Incident log — INC-0010", ref: "INC-0010", text: "x" }, fr).heading,
      card({ ...base, id: "register#PRV-003", title: "ICT provider register — PRV-003 (excerpt)", ref: "PRV-003", text: "x" }, fr).heading,
    ];
    expect(names).toEqual([
      "PSD2, Considérant 15", "AMLR, Annexe III", "Journal des incidents — INC-0010", "Registre des prestataires TIC — PRV-003",
    ]);
  });
});
