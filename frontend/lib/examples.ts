import type { Language } from "./types";

/** Questions of the dev golden set that the stored evaluation shows answered correctly:
 * a regulation, an incident, a policy compared with a rule. */
export const EXAMPLES: Record<Language, string[]> = {
  en: [
    "What are the product and transaction risk factors listed in AMLR Annex III?",
    "Was INC-0010 reported on time, under DORA and under its unit's own policy?",
    "Does the Customer Operations incident policy meet the DORA time limits for the initial notification of a major incident?",
  ],
  fr: [
    "Quelles sont les obligations de délai imposées par l'article 62 de l'AMLR concernant l'obtention et la mise à jour des informations sur les bénéficiaires effectifs pour les entités juridiques ?",
    "Quand l'incident INC-0158 sur kyc-service a-t-il été détecté, classé et notifié ?",
    "La politique de sécurité des paiements de l'unité Paiements respecte-t-elle le plafond des paiements sans contact sans authentification forte ?",
  ],
};
