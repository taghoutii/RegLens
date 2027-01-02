/**
 * Every string of the interface, in English and in French. The type of the French texts is
 * the shape of the English ones, so a missing key does not compile.
 */

import { createContext, useContext } from "react";
import type { Language } from "./types";

const en = {
  seconds: (s: number) => `${s.toFixed(1)} s`,

  // Header
  tagline: "Cited answers from EU regulation and Velora's internal records",
  ready: "Service ready",
  unavailable: "Service unavailable",
  language: "Language",
  newQuestion: "New question",
  newConversation: "New conversation",
  earlier: "Earlier in this conversation",
  followUpPlaceholder: "e.g. And what are the deadlines for those reports?",

  // Question box
  askLabel: "Ask a compliance question",
  placeholder: "e.g. Was INC-0010 reported on time under DORA and the unit's policy?",
  hint: "Name an article, incident (INC-0042) or provider (PRV-003) to match it exactly.",
  ask: "Ask",

  // Empty
  emptyTitle: "Ask about EU payment, e-money and ICT rules, or Velora's own records.",
  scope:
    "DORA and its standards, PSD2, EMD2, GDPR, AMLR, MiCA, the AI Act, plus internal policies, the incident log and the ICT provider register.",
  tryOne: "Try one",

  // Working
  masking: "Personal data masked",
  searching: "Searching and reranking sources",
  writing: "Writing the answer",
  checking: "Checking articles, dates and numbers against the sources",
  wait: "The answer is shown once it has been checked.",

  // Answer
  question: "Question",
  answer: "Answer",
  grounded: "Figures and references checked",
  sourcesUsed: "Sources used",
  cited: (n: number, total: number) => `${n} of ${total} cited`,
  // The counting route reads no passages, so "0 of 0 cited" would be true and misleading.
  // What it counted is shown instead.
  countedRows: "Records counted",
  countedOf: (n: number, total: number) => `${n} of ${total}`,
  personalData: "Personal data",
  masked: (n: number) => (n === 0 ? "None found" : `${n} masked`),
  cache: "Cache",
  fromCache: "From cache",
  totalTime: "Total time",
  showSource: (name: string) => `Show source ${name}`,
  answerReady: (n: number) => `Answer ready, ${n} sources`,

  // No verified answer
  refused: "No verified answer",
  reasonModel: "Reason: the corpus doesn't cover this question.",
  reasonGuard: "Reason: the draft stated a number or article its sources don't contain.",
  refusedHint:
    "The closest sources stay listed. Rephrase with an article, a record id or a regulation in the corpus.",

  // Error
  failed: "The question could not be answered",
  nothingShown: "Nothing from a partial answer was shown.",
  retry: "Try again",
  unreachable: "The service could not be reached.",
  interrupted: "The connection closed before the answer was complete.",
  rejected: "The service did not accept this question.",
  timeout: (seconds: string) => `No answer within ${seconds} s. Try again later.`,
  llmUnreachable: "The language model could not be reached.",
  spendingLimit: "The service has reached its spending limit.",
  internal: "Internal error.",

  // The counting route
  counted: "What was counted",
  countedNote:
    "This answer is a query over the records, not a passage: the criteria say what was counted, and every matching record is listed so the number can be checked by hand.",
  criteria: "Criteria",
  matched: "Matching records",
  noCriteria: "every record of this kind",
  yes: "yes",
  no: "no",
  // The record fields a count can use (docs/api_contract.md). An unknown field falls back to
  // its own name, so a new one appears rather than disappearing.
  criterion: (field: string) =>
    ({
      record: "record",
      classification: "classification",
      severity: "severity",
      owning_unit: "owning unit",
      owning_unit_code: "owning unit",
      system: "system",
      detected_month: "detected in",
      late_initial: "reported late",
      late_classification: "late from classification",
      late_detection: "late from detection",
      critical: "critical",
      exit_plan: "exit plan",
      function: "function",
      topic: "topic",
      language: "language",
      compliant: "compliant",
    })[field] ?? field,
  records: (record: string, n: number) =>
    ({
      incident: n === 1 ? "incident" : "incidents",
      provider: n === 1 ? "provider" : "providers",
      policy: n === 1 ? "policy" : "policies",
    })[record] ?? record,

  // Sources
  sources: "Sources",
  sourcesNote:
    "Sources are passages from the indexed corpus. Articles, dates and numbers in the answer are checked against them.",
  regulation: "Regulation",
  policy: "Internal policy",
  record: "Internal record",
  excerpt: "Excerpt",
  annex: "Annex",
  recital: "Recital",
  incidentLog: "Incident log",
  register: "ICT provider register",

  // Masked personal data
  PERSON: "name masked",
  EMAIL_ADDRESS: "email masked",
  PHONE_NUMBER: "phone masked",
  IBAN_CODE: "IBAN masked",
  API_KEY: "key masked",
  otherMasked: "data masked",
};

export type Texts = typeof en;

// "\u00a0": the space French puts before ":", "?" and units, which must not end a line.
const fr: Texts = {
  seconds: (s) => `${s.toFixed(1).replace(".", ",")}\u00a0s`,

  tagline: "Réponses sourcées sur la réglementation européenne et les documents internes de Velora",
  ready: "Service prêt",
  unavailable: "Service indisponible",
  language: "Langue",
  newQuestion: "Nouvelle question",
  newConversation: "Nouvelle conversation",
  earlier: "Pr\u00e9c\u00e9demment dans cette conversation",
  followUpPlaceholder:
    "ex. Et quels sont les d\u00e9lais pour ces notifications\u00a0?",

  askLabel: "Posez une question de conformité",
  placeholder: "ex. INC-0010 a-t-il été notifié dans les délais de DORA et de la politique de l'unité\u00a0?",
  hint: "Citez un article, un incident (INC-0042) ou un prestataire (PRV-003) pour le retrouver exactement.",
  ask: "Envoyer",

  emptyTitle:
    "Interrogez les règles européennes sur les paiements, la monnaie électronique et les TIC, ou les documents internes de Velora.",
  scope:
    "DORA et ses normes techniques, DSP2, DME2, RGPD, AMLR, MiCA, l'AI Act, ainsi que les politiques internes, le journal des incidents et le registre des prestataires TIC.",
  tryOne: "Exemples",

  masking: "Données personnelles masquées",
  searching: "Recherche et reclassement des sources",
  writing: "Rédaction de la réponse",
  checking: "Vérification des articles, dates et nombres dans les sources",
  wait: "La réponse s'affiche une fois vérifiée.",

  question: "Question",
  answer: "Réponse",
  grounded: "Chiffres et références vérifiés",
  sourcesUsed: "Sources utilisées",
  cited: (n, total) => `${n} sur ${total} ${n > 1 ? "citées" : "citée"}`,
  countedRows: "Enregistrements comptés",
  countedOf: (n, total) => `${n} sur ${total}`,
  personalData: "Données personnelles",
  masked: (n) => (n === 0 ? "Aucune trouvée" : `${n} ${n > 1 ? "masquées" : "masquée"}`),
  cache: "Cache",
  fromCache: "Depuis le cache",
  totalTime: "Temps total",
  showSource: (name) => `Afficher la source ${name}`,
  answerReady: (n) => `Réponse prête, ${n} ${n > 1 ? "sources" : "source"}`,

  refused: "Pas de réponse vérifiée",
  reasonModel: "Motif\u00a0: le corpus ne couvre pas cette question.",
  reasonGuard: "Motif\u00a0: le brouillon citait un nombre ou un article absent de ses sources.",
  refusedHint:
    "Les sources les plus proches restent affichées. Reformulez avec un article, un identifiant ou un règlement du corpus.",

  failed: "La question n'a pas pu être traitée",
  nothingShown: "Aucune réponse partielle n'a été affichée.",
  retry: "Réessayer",
  unreachable: "Le service est injoignable.",
  interrupted: "La connexion s'est fermée avant la fin de la réponse.",
  rejected: "Le service n'a pas accepté cette question.",
  timeout: (seconds) => `Pas de réponse en ${seconds}\u00a0s. Réessayez plus tard.`,
  llmUnreachable: "Le modèle de langage est injoignable.",
  spendingLimit: "Le service a atteint sa limite de dépenses.",
  internal: "Erreur interne.",

  sources: "Sources",
  sourcesNote:
    "Les sources sont des passages du corpus indexé. Les articles, dates et nombres de la réponse y sont vérifiés.",
  counted: "Ce qui a été compté",
  countedNote:
    "Cette réponse est une requête sur les enregistrements, non un passage : les critères disent ce qui a été compté, et chaque enregistrement correspondant est listé pour que le nombre puisse être vérifié à la main.",
  criteria: "Critères",
  matched: "Enregistrements correspondants",
  noCriteria: "tous les enregistrements de ce type",
  yes: "oui",
  no: "non",
  criterion: (field) =>
    ({
      record: "type",
      classification: "classification",
      severity: "gravité",
      owning_unit: "unité responsable",
      owning_unit_code: "unité responsable",
      system: "système",
      detected_month: "détecté en",
      late_initial: "notifié en retard",
      late_classification: "retard depuis la classification",
      late_detection: "retard depuis la détection",
      critical: "critique",
      exit_plan: "plan de sortie",
      function: "fonction",
      topic: "sujet",
      language: "langue",
      compliant: "conforme",
    })[field] ?? field,
  records: (record, n) =>
    ({
      incident: n === 1 ? "incident" : "incidents",
      provider: n === 1 ? "prestataire" : "prestataires",
      policy: n === 1 ? "politique" : "politiques",
    })[record] ?? record,
  regulation: "Réglementation",
  policy: "Politique interne",
  record: "Document interne",
  excerpt: "Extrait",
  annex: "Annexe",
  recital: "Considérant",
  incidentLog: "Journal des incidents",
  register: "Registre des prestataires TIC",

  PERSON: "nom masqué",
  EMAIL_ADDRESS: "e-mail masqué",
  PHONE_NUMBER: "téléphone masqué",
  IBAN_CODE: "IBAN masqué",
  API_KEY: "clé masquée",
  otherMasked: "donnée masquée",
};

export const TEXTS: Record<Language, Texts> = { en, fr };

const TextsContext = createContext<Texts>(en);
export const TextsProvider = TextsContext.Provider;
export const useTexts = () => useContext(TextsContext);

const MESSAGES = [
  "unreachable", "interrupted", "rejected", "llmUnreachable", "spendingLimit", "internal",
] as const;

/** An error message in the language of the interface. The API writes its own in English
 * (docs/api_contract.md); one this version does not know is shown as received. */
export function errorText(message: string, t: Texts): string {
  const seconds = /^No answer within (\S+) s\./.exec(message)?.[1];
  if (seconds) return t.timeout(seconds);
  const key = MESSAGES.find((k) => en[k] === message);
  return key ? t[key] : message;
}

/** The words the API writes in English in titles and references ("PSD2, Recital 15"). */
export function sourceName(name: string, t: Texts): string {
  return name
    .replace(/, Annex (?=\S+$)/, `, ${t.annex} `)
    .replace(/, Recital (?=\S+$)/, `, ${t.recital} `)
    .replace(/^Incident log(?= — )/, t.incidentLog)
    .replace(/^ICT provider register(?= — )/, t.register);
}

/** The name of a masked placeholder: "PERSON" -> "name masked". */
export function maskedLabel(entity: string, t: Texts): string {
  switch (entity) {
    case "PERSON":
    case "EMAIL_ADDRESS":
    case "PHONE_NUMBER":
    case "IBAN_CODE":
    case "API_KEY":
      return t[entity];
    default:
      return t.otherMasked;
  }
}
