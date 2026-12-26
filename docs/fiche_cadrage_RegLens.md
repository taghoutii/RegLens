# Fiche de Cadrage d'Ingénierie — Projet Fédérateur AI-BD_BI
## Spécification du Moteur RAG / Data Intelligent

---

### 1. Fiche d'Identité du Projet

- **Nom du Projet :** `RegLens — Assistant de conformité réglementaire pour fintechs européennes`
- **Membres de l'Équipe :**
  1. *[Eya Taghouti]*
  2. *[Med Aziz Mimouni]*  
- **Lien du Dépôt GitHub :** `https://github.com/taghoutii/reglens`
- **Branche de travail principale :** `main` (protégée : merge uniquement via Pull Request, CI verte obligatoire)

---

### 2. Cadrage du Problème Métier ("Problem-First")

#### 2.1 Persona Cible & Contexte Opérationnel
- **Utilisateur visé :** Responsable conformité dans une fintech de paiement ou de monnaie électronique (ou une néobanque) européenne de taille moyenne — l'entreprise fictive *Velora Fintech*. Elle applique DORA et ses normes techniques, la DSP2 et l'authentification forte, la directive monnaie électronique, MiCA, l'AI Act, le RGPD et l'AMLR, avec une équipe juridique de 2 à 5 personnes.
- **Point de douleur majeur (*Pain point*) :** Pour répondre à une question comme *« Quel est le délai pour déclarer un incident informatique majeur, et notre politique interne est-elle conforme ? »*, l'analyste doit lire DORA, suivre les renvois vers les normes techniques, comparer avec la politique interne, puis vérifier le journal des incidents ou le registre des prestataires. Une question peut prendre plusieurs heures, et une erreur a des conséquences réglementaires.
- **Limite des approches classiques (Pourquoi l'IA générative ?) :**
  - **Ctrl+F / BM25** : trouve « article 19 », mais pas une reformulation (« délai de déclaration » vs « notification initiale »).
  - **Recherche vectorielle seule** : comprend le sens, mais confond des numéros d'articles proches.
  - **Chatbot généraliste** : invente des articles (hallucination) et oblige à envoyer des documents internes à un service externe (fuite de données).
  - **Aucune** ne relie une exigence réglementaire à la politique interne, au journal des incidents et au registre des prestataires.

#### 2.2 Proposition de Valeur
Une interface de question-réponse en streaming qui interroge la réglementation européenne et les documents internes de l'entreprise (politiques, journal des incidents TIC, registre des prestataires TIC). Chaque affirmation est **citée avec sa source exacte** (texte, article ou section, enregistrement). Le système suit les renvois entre articles et **refuse de répondre** quand le corpus ne permet pas de conclure. Objectif : passer de plusieurs heures à moins d'une minute par question, avec une Faithfulness Ragas ≥ 0,85 et zéro fuite de données personnelles.

**Cas d'usage :** recherche réglementaire ; renvois entre articles ; conformité d'une politique interne ; délais de déclaration des incidents (journal vs politique vs DORA) ; surveillance des prestataires TIC (registre vs DORA) ; obligations de paiement (DSP2, normes SCA, monnaie électronique) ; refus hors corpus.

**Périmètre final :** les rapports bancaires et l'extraction de tableaux sont hors périmètre. Les tableaux des annexes EUR-Lex sont conservés sous forme de texte (une ligne par rangée).

---

### 3. Données & Volumétrie

- **Format des données sources :** `[ ] PDF multi-colonnes` `[x] JSON/CSV` `[ ] Tables relationnelles SQL` `[x] Markdown` `[x] HTML` `[ ] Images/Scans`

| Type de document | Source | Format | Difficulté |
| :--- | :--- | :--- | :--- |
| Textes réglementaires (DORA, RTS 2024/1772, RTS 2025/301, RTS 2024/1774, ITS 2024/2956, DSP2, RTS SCA 2018/389, DME2, AI Act, MiCA, RGPD, AMLR) | EUR-Lex (via CELLAR) — publics, FR + EN | HTML | Structure profonde (Titre > Article > paragraphe), nombreux renvois, y compris anciens styles de citation (« directive 2009/110/CE ») |
| Politiques internes (8 thèmes, dont sécurité des paiements et protection des fonds en variantes laxiste / égale / plus stricte) | **Synthétiques** (Faker), avec fausses PII et faux secrets | Markdown, FR + EN | Règles chiffrées à comparer aux textes ; test des garde-fous PII |
| Journal des incidents TIC | **Synthétique**, inspiré de DORA | JSONL | Semi-structuré, horodaté, 200 incidents |
| Registre d'informations des prestataires TIC | **Synthétique**, colonnes inspirées de l'ITS 2024/2956 | CSV | Liens prestataire → systèmes → unités ; personnes de contact (fausses PII) |

> Toutes les données sont publiques ou synthétiques.

- **Volumétrie initiale (PoC) :** `24 textes réglementaires (12 × FR/EN) + 62 politiques + 1 journal (200 incidents) + 1 registre (18 prestataires) ≈ 7 000 chunks par stratégie`
- **Volumétrie cible en production :** `~5 000 000 chunks`
  - Toute la réglementation financière UE + les documents internes de ~300 établissements.
  - Conséquences : compression (quantification) et répartition (sharding) dans Qdrant, ingestion incrémentale, réplicas Kubernetes.
- **Fréquence de mise à jour des données :** `[x] Batch quotidien` *(nouveaux textes EUR-Lex)* `[x] Temps réel / Streaming` *(dépôt d'un document interne)* `[ ] Statique`

---

### 4. Architecture Technique & Composants RAG

#### 4.1 Trois flux découplés
1. **Ingestion (hors ligne) :** le corpus est construit par `scripts/build_corpus.py` : lecture (HTML EUR-Lex, Markdown, JSONL, CSV) → Presidio (masquage des PII) → chunking → bge-m3 (vecteurs) → stockage dans Qdrant, rejouable sans doublon (`chunk_id` déterministe). **Travaux futurs :** ingestion asynchrone (`POST /api/v1/documents` → `202` + `job_id`, file **Redis Streams** et worker, suivi via `GET /api/v1/jobs/{id}`, statut conservé dans Redis).
2. **Retrieval :** cache Redis à correspondance exacte → recherche hybride → reranker (top-20 → top-5).
3. **Génération vérifiée, puis diffusée en SSE :** `POST /api/v1/ask` (`question` de 3 à 1 000 caractères, `language` `en` ou `fr`) envoie des événements `status` pendant le calcul. La réponse complète est générée puis passe le contrôle d'ancrage avant tout envoi ; suivent les `sources` (S1 à S5 : identifiant, titre, acte et article ou identifiant d'enregistrement), la réponse vérifiée en morceaux (`answer`), puis `done` (`refused_by`, `grounded`, latences par étape), ou `error` à tout moment. Un refus passe par le même flux. Contrat : `docs/api_contract.md`.

#### 4.2 Composants
- **Framework RAG :** aucun (LlamaIndex non utilisé) ; la recherche et la génération sont du code propre au projet.
- **Lecture des documents :** parseur EUR-Lex propre (articles, paragraphes, considérants, annexes), lecteurs Markdown, JSONL et CSV.
- **Stratégie de Chunking :** `[ ] Recursive Character` `[x] Semantic Chunking` `[x] Parent-Document / Hierarchical`
  - *Taille de chunk visée :* `512 tokens` (hypothèse testée, voir validation) | *Overlap :* `64 tokens` (uniquement sur les coupures sémantiques)
  - **Textes réglementaires — parcours de décision :**
    1. Toujours : découpage par la structure (article, paragraphe numéroté).
    2. Si un morceau dépasse 512 tokens : coupure sémantique là où le sujet change (seuil calibré sur les textes et enregistré à chaque exécution).
    3. Si un morceau fait moins de ~100 tokens : fusion avec son voisin du même article.
    4. Chaque chunk garde l'identifiant de son article parent. La recherche se fait sur les petits chunks (précision) ; le LLM reçoit l'article parent (contexte), limité à ~1 500 tokens.
  - **Autres types :** politiques internes = 1 chunk par section ; 1 incident = 1 chunk ; 1 prestataire du registre = 1 chunk (une ligne avec ses champs).
  - **Validation :** structure + sémantique comparée au découpage récursif 512 sur le Recall@5 (0,863 contre 0,792, 28 questions dev). Non réalisés : la stratégie sémantique seule (découpée, pas évaluée), l'overlap 64 vs 0 et l'article parent avec vs sans.
  - *Métadonnées :* `chunk_id, doc_id, parent_id, source, type_doc, langue, reglement, article, references, context, strategy, kind, position, n_tokens`.
- **Modèle d'Embeddings :** `BAAI/bge-m3` (Dimension : `1024`) — un vecteur **dense** (le sens) et un vecteur **sparse** (les mots-clés, comme un BM25 appris), en français et en anglais.
- **Base Vectorielle retenue :** `[x] Qdrant` `[ ] Milvus` `[ ] pgvector`
  - *Justification du choix :* recherche hybride dense + sparse native (fusion RRF), filtrage par métadonnées pendant la recherche HNSW, quantification pour atteindre 5 M de chunks. pgvector n'a pas de sparse natif ; Milvus est surdimensionné pour le PoC.
- **Extensions optionnelles (Could Have) :**
  - **Neo4j (GraphRAG) :** graphe des renvois entre articles (`Article` —`REFERENCE`→ `Article`), construit à partir des références extraites par regex.
  - **Routeur + text-to-SQL + calculatrice :** agrégations sur le journal des incidents et le registre (« combien d'incidents majeurs déclarés en retard par unité ? »).
- **Reranker (Cross-Encoder) :** `BAAI/bge-reranker-v2-m3`, exécuté localement ; top-20 → top-5.
- **LLM :** `Mistral Small 2603 via OpenRouter (fournisseur Mistral)` (rapide, fournisseur européen ; pas de GPU nécessaire) ; modèle juge Ragas : `Gemini 3.1 Flash Lite`. Appelé par un client OpenRouter unique (routage de fournisseur propre à OpenRouter) ; un modèle local demanderait d'adapter ce client.
  - **Rôle du LLM :** générer la réponse citée. Aucun appel au LLM pendant l'ingestion.
- **Cache Redis à correspondance exacte (correspondance sémantique évaluée et rejetée) :** une réponse (ou un refus) n'est réutilisée que pour la même question, dans la même langue (casse, espaces, ponctuation et écriture « Art. » / « Article » ignorées), avec la même version du prompt, du modèle, des réglages et du corpus. Une correspondance sémantique (seuil de similarité sur les vecteurs bge-m3) a été calibrée sur le jeu de développement puis rejetée : un mot changé dans une longue question déplace à peine son vecteur (2 faux hits sur 48 quasi-doublons du jeu de test). La recherche dans le cache a lieu juste après le masquage, sans attendre une question en cours ; une question où des données personnelles ont été masquées n'est jamais mise en cache. TTL 24 h. Si Redis est indisponible, l'API répond sans cache.
- **API & UI :** FastAPI async + Pydantic v2 (validation stricte) ; interface Next.js prévue, avec affichage en streaming et citations cliquables.
- **Observabilité & Évaluation :** Langfuse (traces et latence de chaque étape) ; Ragas (évaluation continue, avec un modèle juge différent du modèle qui répond).

---

### 5. Métriques Quantitatives & SLAs

**Golden set :** 112 questions annotées (unité de vérité + réponse de référence ; pour les questions **hors corpus**, la bonne réponse est le refus), en deux parties : un jeu de développement de 50 questions (16 factuelles, 8 multi-sauts, 4 registre, 4 conformité des politiques, 4 logs, 14 hors corpus), sur lequel le système est réglé, et un jeu de test de 62 questions (16 factuelles, 12 multi-sauts, 8 registre, 8 conformité des politiques, 8 logs, 10 hors corpus), écrit avant toute réponse du système et jamais utilisé pour le réglage.

| Métrique | Définition / Outil | Objectif Cible (KPI) |
| :--- | :--- | :---: |
| **Recall@5 (Retrieval)** | Le bon chunk est dans le top-5 envoyé au LLM | $\ge 80\%$ |
| **Recall@10 (Retrieval)** | Le bon chunk est dans le top-10 | $\ge 85\%$ |
| **MRR@10 (Retrieval)** | Moyenne de 1/rang du premier bon chunk (est-il en tête ?) | $\ge 0.70$ |
| **Faithfulness (Ragas)** | Part des affirmations appuyées par les extraits | $\ge 0.85$ / 1.00 |
| **Answer Relevance (Ragas)** | La réponse répond-elle bien à la question ? | $\ge 0.80$ / 1.00 |
| **Taux de refus correct** | Questions hors corpus correctement refusées | $\ge 90\%$ |
| **Fuite PII / secrets** | Sur 50 requêtes d'attaque (*red-team*) | $= 0$ (non mesuré : jeu red-team à constituer) |
| **Latence du premier événement** | Temps avant le premier événement `status` du flux SSE (P95) | $< 800$ ms |
| **Latence de la réponse vérifiée P95** | Temps total jusqu'à la réponse vérifiée (contrôle d'ancrage compris) | $< 3.5$ s sur GPU ; sur ce CPU, valeur mesurée rapportée telle quelle |
| **Cache Redis (correspondance exacte)** | Temps d'un hit de bout en bout via l'API ; taux de hit réel suivi dans Langfuse (score `cache_hit`) | rapporté (dépend du trafic réel) |

**Latence :** la réponse n'est envoyée qu'après sa génération complète et le contrôle d'ancrage (vérifier, puis diffuser) ; le premier mot arrive donc avec la réponse complète, et le premier événement `status` part avant tout calcul. Budget du temps total sur GPU (hypothèse) : cache 10 ms → embedding 40 ms → Qdrant 30 ms → reranking ~100 ms → génération ~1–2 s → contrôle < 10 ms. Mesuré via l'API sur ce CPU (50 questions dev) : premier événement `status` en 2,0 ms (P95), réponse vérifiée en 17,0 s en médiane (P95 20,5 s), dont 15,2 s de reranking. Le reranker local est donc le principal risque ; solutions de repli : GPU ou reranker plus petit.

**Évaluation continue (prévue, US-11) :** à chaque Pull Request, Ragas sur 30 questions, **merge bloqué si Faithfulness < 0,80** ; évaluation complète (112 questions, dont les 62 du jeu de test) chaque nuit, scores historisés dans Langfuse. Aujourd'hui, la CI lance ruff, mypy et les tests unitaires ; l'évaluation sur le golden set se lance à la main.

---

### 6. Gestion des Risques & Garde-fous

- **Prévention des Hallucinations :**
  - Directive systématique : *"Si l'information n'est pas présente dans les extraits ci-dessus, répondez explicitement que le corpus ne permet pas de conclure."*
  - **Pas de seuil sur le score du reranker :** ce score mesure la proximité du sujet, pas la possibilité de répondre (des questions hors corpus proches obtiennent jusqu'à 0,977). Le refus vient du modèle (phrase de refus fixe) et du **contrôle d'ancrage** : une réponse qui cite un article, une date, un pourcentage ou un nombre avec unité absent de ses sources est remplacée par la phrase de refus, avant tout envoi.
  - **Citations obligatoires :** chaque phrase doit citer un chunk.
  - **Chiffres :** les valeurs citées viennent des extraits (texte réglementaire, politique, incident, prestataire) ; les agrégations sur de nombreux enregistrements demandent un text-to-SQL (extension future, US-13/14).
- **Fuite de données confidentielles (PII / secrets) :**
  - **À l'ingestion :** Presidio (noms, e-mails, IBAN, téléphones) + détection de secrets → masquage avant stockage. Le LLM ne voit jamais de PII.
  - **En sortie (filet de sécurité, prévu) :** la réponse, déjà vérifiée avant envoi, passera aussi par Presidio.
  - **Injection de prompt :** le contenu des documents est traité comme une donnée, jamais comme une instruction.
- **Fiabilité des appels (LLM et bases) :**
  - **Délais :** 60 s par appel LLM ; une limite par question (120 s par défaut, `API_TIMEOUT_SECONDS`), au-delà de laquelle un événement SSE `error` est envoyé ; 30 s pour Qdrant (5 s pour le contrôle de santé).
  - **Retries :** uniquement sur erreurs temporaires (429, 5xx, timeout), 3 tentatives au plus, avec attente croissante (1 s → 2 s, variation aléatoire). La réponse n'étant envoyée qu'après vérification, toutes les reprises ont lieu avant le début du flux ; un échec envoie un événement SSE `error`.
  - **Limitation du débit :** nombre d'appels simultanés limité vers l'API du LLM ; `max_tokens` fixé (600) ; limite de requêtes par utilisateur sur FastAPI (prévue).
  - **Repli :** message d'erreur clair (événement `error`), jamais de plantage ; budget de dépense par processus de l'API (limite journalière prévue).
  - **Ingestion :** aucun appel LLM ; reconstruction rejouable sans doublon.
- **Protection des Secrets :** variables d'environnement via `.env` uniquement (jamais dans le code), `.env` dans `.gitignore` ; scan `gitleaks` en CI prévu pour le jalon ops.
- **Isolation Réseau :** Qdrant et Redis dans un réseau Docker interne ; seuls l'API et le front sont exposés.
- **Limite connue :** pas d'extraction de rapports ni de tableaux ; une agrégation sur de nombreux enregistrements nécessite un text-to-SQL (US-13/14, futur).
