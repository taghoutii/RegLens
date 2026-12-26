# Backlog Technique MoSCoW — Projet Fédérateur AI-BD_BI
## Découpage Agile des User Stories & Critères d'Acceptation

**Projet :** RegLens — Assistant de conformité réglementaire pour fintechs européennes
**Corpus :** textes réglementaires UE (FR + EN), politiques internes synthétiques (avec fausses PII), journal d'incidents TIC synthétique, registre synthétique des prestataires TIC. Rapports bancaires et extraction de tableaux hors périmètre.
**Cas d'usage :** recherche réglementaire, renvois entre articles, conformité des politiques, délais de déclaration des incidents, surveillance des prestataires TIC, obligations de paiement, refus hors corpus.
**Golden set :** 112 questions annotées, en deux parties : un jeu de développement de 50 questions (16 factuelles, 8 multi-sauts, 4 registre, 4 conformité des politiques, 4 logs, 14 hors corpus), sur lequel le système est réglé, et un jeu de test de 62 questions (16 factuelles, 12 multi-sauts, 8 registre, 8 conformité des politiques, 8 logs, 10 hors corpus), écrit avant toute réponse du système et jamais utilisé pour le réglage.

---

## 1. MUST HAVE (Indispensables pour la Livraison Finale S7)

*Ce sont les fonctionnalités non négociables qui conditionnent la validation du diplôme d'ingénieur.*

| ID | User Story Technique | Critères d'Acceptation (DoD) | Séance Cible |
| :-: | :--- | :--- | :-: |
| **US-01** | **Ingestion & Chunking Structuré**<br>En tant que Data Engineer, je veux découper le corpus en chunks avec métadonnées pour un indexage précis et des citations exactes. | - Corpus construit hors ligne (`scripts/build_corpus.py`), rejouable sans doublon (`chunk_id` déterministe, upsert).<br>- Travaux futurs : ingestion asynchrone (`POST /api/v1/documents` → `202` + `job_id`, worker Redis Streams, statut via `GET /api/v1/jobs/{id}`, 3 essais par document puis statut `failed`, un échec ne bloquant pas les autres).<br>- Lecture du HTML EUR-Lex (articles, paragraphes, considérants, annexes ; tableaux d'annexe en lignes de texte), des politiques (Markdown), du journal (JSONL) et du registre (CSV) ; chunking en 4 niveaux : structure → coupure sémantique si > 512 tokens (overlap 64) → fusion si < ~100 tokens → lien vers l'article parent ; 1 section de politique, 1 incident, 1 prestataire = 1 chunk.<br>- Stratégie validée : 3 stratégies comparées sur le Recall@5.<br>- Métadonnées par chunk : `chunk_id`, `doc_id`, `parent_id`, `source`, `type_doc`, `langue`, `reglement`, `article`, `references` (articles cités), `context` (titre et chemin de l'unité, placé devant le texte à l'embedding), `strategy`, `kind`, `position`, `n_tokens`.<br>- PII masquées par Presidio avant stockage : 100 % des valeurs plantées masquées (graines 42 et 43), 0 PII dans Qdrant. | **S2** |
| **US-02** | **Indexation Vectorielle HNSW**<br>En tant que système RAG, je veux insérer les vecteurs dans Qdrant pour une recherche rapide et filtrable. | - Qdrant lancé via Docker Compose (réseau interne).<br>- Vecteur dense `bge-m3` (1024) en index HNSW, distance Cosine, + vecteur sparse dans la même collection.<br>- Index sur `reglement`, `type_doc`, `langue` pour filtrer pendant la recherche.<br>- Temps d'insertion mesuré et rapporté à titre d'information (indexation hors ligne, pas de cible). | **S2** |
| **US-03** | **Retrieval Hybride & Reranking**<br>En tant que moteur de recherche, je veux combiner sens et mots-clés puis reranker, pour trouver un article par son sens *ou* par son numéro. | - Top-20 en recherche hybride (dense + sparse `bge-m3`, fusion RRF), comparée à une baseline lexicale : la recherche sparse seule (poids lexicaux appris de `bge-m3`), qui remplace BM25 ; filtres par métadonnées.<br>- Cross-Encoder `bge-reranker-v2-m3` → Top-5.<br>- Recall@5 $\ge 80\%$ (et Recall@10 $\ge 85\%$, MRR@10 $\ge 0.70$) sur le golden set, avec un script reproductible. | **S3** |
| **US-04** | **API REST FastAPI & Schémas Pydantic v2**<br>En tant qu'application cliente, je veux des endpoints typés et validés. | - Schémas stricts (`strict=True`, `extra="forbid"`) : `AskRequest` (`question` 3–1 000 caractères, `language` `en` ou `fr` obligatoire) et un modèle par événement SSE (contrat : `docs/api_contract.md`).<br>- Code 422 immédiat si question vide ou hors limites, langue absente ou inconnue, ou champ inconnu.<br>- `GET /api/v1/health` : 200 si Qdrant répond et les modèles sont chargés, sinon 503.<br>- Documentation Swagger générée (`/docs`). | **S4** |
| **US-05** | **Génération de Réponse en Streaming SSE**<br>En tant que responsable conformité, je veux suivre l'avancement puis recevoir la réponse vérifiée avec ses sources, et un refus plutôt qu'une invention. | - `POST /api/v1/ask` émet `status` (étapes) → `sources` → `answer` (réponse vérifiée, en morceaux) → `done` (`refused_by`, `grounded`, latences), ou `error` à tout moment.<br>- Vérifier, puis diffuser : la réponse complète passe le contrôle d'ancrage avant tout envoi ; un refus (du modèle ou du contrôle) passe par le même flux.<br>- Sources : libellé S1–S5, identifiant, titre, acte et article ou identifiant d'enregistrement, passage lu par le modèle, indication d'extrait.<br>- Premier événement `status` en $< 800$ ms (P95) ; réponse vérifiée en $< 3.5$ s (P95) sur GPU, valeur mesurée rapportée telle quelle sur CPU.<br>- Appels LLM protégés : délai par appel, limite par question, retries avec attente croissante sur 429 / 5xx / timeout (tous avant le début du flux), appels simultanés limités ; une panne devient un événement `error`.<br>- Pas de seuil sur le score du reranker : le refus (« le corpus ne permet pas de conclure ») vient du modèle et du contrôle d'ancrage ; refus correct $\ge 90\%$ hors corpus.<br>- Sortie vérifiée par Presidio : 0 fuite sur 50 requêtes d'attaque. | **S4 / S5** |
| **US-06** | **Interface Web Réactive (Next.js)**<br>En tant qu'analyste, je veux poser ma question et voir l'avancement (`status`), puis la réponse vérifiée avec ses sources. | - États : attente, chargement, réponse, refus, erreur.<br>- Interface en français et en anglais.<br>- Sources toujours visibles à côté de la réponse (dessous sur téléphone) : passage exact lu par le modèle, document, article ou section ; un clic sur une citation met sa source en évidence.<br>- Aucun rechargement de page. | **S5** |
| **US-07** | **Assurance Qualité & CI/CD Automatisée**<br>En tant que Lead Developer, je veux que chaque commit lance les tests et le linter Ruff. | - 4 tests Pytest (LLM et Qdrant simulés, sans coût) :<br>1. le chunking ne coupe pas un article et remplit les métadonnées ;<br>2. l'API renvoie 422 sur une question vide ;<br>3. le retrieval renvoie un Top-5 trié par le reranker ;<br>4. le flux SSE émet `status` → `sources` → `answer` → `done`, un refus passe par `done.refused_by`, et une panne donne un événement `error`.<br>- `ruff` et `mypy` dans GitHub Actions ; merge bloqué si échec. `gitleaks` : prévu pour le jalon ops (déploiement). | **S6** |
| **US-08** | **Conteneurisation de Production Multi-Stage**<br>En tant qu'ingénieur DevOps, je veux déployer tout le système via un Docker Compose de production sécurisé. | - Dockerfiles multi-stage, utilisateur non-root (API, worker, front).<br>- Bases sur un réseau Docker interne ; seuls l'API et le front sont exposés.<br>- Secrets uniquement par variables d'environnement ; healthchecks sur chaque service.<br>- Limite de dépense LLM journalière pour l'API (remplace l'arrêt actuel par processus, qui bloque l'API jusqu'au redémarrage). | **S7** |

---

## 2. SHOULD HAVE (Forte Valeur Ajoutée Industrielle)

*Fonctionnalités renforçant la robustesse et la maturité MLOps de la solution.*

| ID | User Story Technique | Critères d'Acceptation | Séance Cible |
| :-: | :--- | :--- | :-: |
| **US-09** | **Tracing MLOps Distribué (Langfuse)**<br>En tant que responsable IA, je veux tracer chaque étape pour trouver ce qui ralentit le système. | - Latence par étape : cache, embedding, recherche, reranking, LLM (et routeur s'il existe).<br>- Tokens consommés et coût estimé par requête.<br>- Suivi de la latence du premier événement et du temps total jusqu'à la réponse vérifiée (P95).<br>- Jalon API : question de l'utilisateur masquée par Presidio avant le tracing (à côté du garde PII de sortie). | **S3 / S4** |
| **US-10** | **Cache Redis à correspondance exacte (correspondance sémantique évaluée et rejetée)**<br>En tant qu'architecte, je veux réutiliser les réponses aux questions déjà posées pour gagner du temps et des appels LLM. | - Hit seulement pour la même question (casse, espaces, ponctuation et « Art. » / « Article » ignorés), dans la même langue, avec les mêmes versions du prompt, du modèle, des réglages et du corpus.<br>- Correspondance sémantique évaluée (seuil calibré sur le jeu de développement, vérifié une fois sur des paires du jeu de test) et rejetée : faux hits sur des quasi-doublons à un mot près.<br>- Recherche dans le cache en $< 50$ ms, juste après le masquage ; si Redis est indisponible, l'API répond sans cache.<br>- Anciennes entrées inaccessibles après un changement de corpus, de prompt ou de modèle (TTL 24 h configurable).<br>- Taux de hit réel suivi dans Langfuse. | **S4** |
| **US-11** | **Évaluation Continue Ragas**<br>En tant que Data Scientist, je veux évaluer automatiquement les réponses sur le golden set. | - Évaluation chaque nuit sur le golden set (112 questions, dont les 62 du jeu de test) : Faithfulness $\ge 0.85$, Answer Relevance $\ge 0.80$.<br>- 30 questions en CI : merge bloqué si Faithfulness $< 0.80$.<br>- Modèle juge différent du modèle qui répond ; scores historisés dans Langfuse. | **S3** |

---

## 3. COULD HAVE (Différenciateurs M2 Optionnels)

*Fonctionnalités avancées pour les équipes visant l'excellence d'ingénierie.*

| ID | User Story Technique | Critères d'Acceptation |
| :-: | :--- | :--- |
| **US-12** | **Manifestes Kubernetes de Déploiement** | Deployments (API, worker, front), Services, ConfigMaps, Secrets, Ingress et HPA ; testé sur kind ou minikube. |
| **US-13** | **Routage Agentique Multi-Outils (Query Routing)** | Routeur sémantique sans LLM (< 50 ms) : compare la question à 10–20 exemples par route. Routes : recherche hybride (par défaut), requête SQL sur le journal des incidents et le registre (text-to-SQL par le LLM), calculatrice (délais, totaux), graphe (US-15). Bonne route choisie sur $\ge 90\%$ du golden set. |
| **US-14** | **Agrégations Exactes sur les Enregistrements** | Journal des incidents et registre chargés dans une base relationnelle ; réponses chiffrées exactes (comptages, délais, totaux par unité ou prestataire) via US-13. Un jeu de questions d'agrégation est défini avec ses réponses tirées de la vérité terrain. |
| **US-15** | **GraphRAG des Renvois Réglementaires** *(ajout RegLens)* | Graphe Neo4j des renvois entre articles (regex) et des obligations (LLM) ; Neo4j renvoie les articles liés, leur texte est lu dans Qdrant. Gain de Recall@5 mesuré sur les 12 questions multi-sauts du jeu de test par rapport à la recherche hybride seule. |

---

## 4. WON'T HAVE (Exclus du Périmètre Projet)

*Ces éléments sont explicitement exclus pour éviter la dispersion :*
- Entraînement complet *from scratch* ou pré-entraînement de fondations de modèles LLM 70B.
- Facturation SaaS complète avec paiement Stripe et gestion d'abonnements complexes.
- Interface mobile native iOS / Android (l'interface web responsive suffit amplement).
- Rapports bancaires, extraction de PDF et de tableaux.
- Description automatique des images et graphiques.
- Avis juridique engageant : RegLens cite et résume, la décision reste humaine.
- Données clients réelles : uniquement des données publiques et synthétiques.
