"""Application settings, read from environment variables and the `.env` file.

Every URL, key and threshold used by the code comes from here, so nothing is
hard-coded in the logic and tests can override values easily.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    """Typed view of the configuration. Field names map to UPPER_CASE env vars."""

    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    # Corpus locations (relative to the repository root, where scripts are run)
    data_dir: Path = Path("data")
    synthetic_seed: int = 42

    @property
    def sources_file(self) -> Path:
        return self.data_dir / "sources.yaml"

    @property
    def raw_dir(self) -> Path:
        """Corpus files. Ingestion reads this folder and nothing else."""
        return self.data_dir / "raw"

    @property
    def ground_truth_dir(self) -> Path:
        """What the synthetic generator planted (PII, late incidents…). Never ingested,
        so it sits next to data/raw/, not inside it."""
        return self.data_dir / "ground_truth"

    @property
    def processed_dir(self) -> Path:
        """Derived artifacts (parsed documents, chunks). Always PII-masked."""
        return self.data_dir / "processed"

    @property
    def results_dir(self) -> Path:
        """Committed experiment results (the evidence for every reported number)."""
        return Path("results")

    @property
    def ablations_dir(self) -> Path:
        """Results of alternative configurations (baselines, variants tested and
        rejected), kept apart from the results of the pipeline in use."""
        return self.results_dir / "ablations"

    # PII masking (Presidio). spaCy model per language: md. lg was measured on planted names
    # and missed more of them than md, at a larger size.
    pii_spacy_models: dict[str, str] = {"en": "en_core_web_md", "fr": "fr_core_news_md"}
    # Context recognizer: mask the name after "Owner:", "Deputy:", "Responsable :" ...
    pii_context_names: bool = True
    # Texts per spaCy nlp.pipe batch.
    pii_batch_size: int = 64
    # Minimum recognizer score to mask a span. Low on purpose: missing PII is worse than
    # masking a harmless word (false positives are counted and reported instead).
    pii_score_threshold: float = 0.35
    # Regions used to validate phone numbers (the synthetic corpus has UK and FR numbers).
    pii_phone_regions: list[str] = ["GB", "FR"]

    # Embedding model: bge-m3 (FR + EN). Chunking uses its tokenizer (chunk sizes) and its
    # dense vectors (semantic cuts); indexing and search use its dense and sparse vectors.
    embedding_model: str = "BAAI/bge-m3"
    embedding_batch_size: int = 32

    @property
    def embedding_cache_dir(self) -> Path:
        """Sentence vectors already computed, so a rebuild embeds only new sentences.
        Derived from masked text only; safe to delete (it is rebuilt on the next run)."""
        return self.data_dir / "cache" / "embeddings"

    # Chunking (structure + semantic, the main strategy; compared with the recursive baseline
    # in results/EXPERIMENTS.md, "Retrieval").
    chunk_max_tokens: int = 512
    chunk_min_tokens: int = 100  # a smaller piece is merged with its neighbour
    chunk_overlap_tokens: int = 64  # only on semantic cuts (and in the recursive strategy)
    # Semantic cut threshold. None = calibrate at each run: the `chunk_semantic_percentile`-th
    # percentile of consecutive-sentence similarity inside the pieces that need a cut. A
    # value (CHUNK_SEMANTIC_THRESHOLD) fixes it. The value used is written with the chunks
    # (data/processed/chunks/run.json).
    chunk_semantic_threshold: float | None = None
    chunk_semantic_percentile: float = 5.0
    # Log events that are noise for a question (left out of incident chunks).
    chunk_incident_noise_events: list[str] = ["monitoring"]

    # Chunk embedding (bge-m3 dense + sparse). Chunks are at most chunk_max_tokens plus a
    # context line, so 1024 tokens never truncates one (truncations are logged).
    embedding_max_length: int = 1024
    # Tokens per batch (texts x longest text): bounds memory, batches texts of similar size.
    embedding_token_budget: int = 8192

    @property
    def vectors_dir(self) -> Path:
        """Chunk vectors per strategy, so a rerun embeds only new or changed chunks.
        Derived from masked text only; safe to delete."""
        return self.data_dir / "cache" / "vectors"

    # Vector database
    # 127.0.0.1, not localhost: on Windows "localhost" tries IPv6 first, and Docker listens
    # on IPv4 only, which adds about 2 s to every request.
    qdrant_url: str = "http://127.0.0.1:6333"
    qdrant_collection_prefix: str = "reglens"  # one collection per strategy: reglens_<strategy>
    qdrant_upsert_batch: int = 64
    # Time limit of a Qdrant request (s): searches at question time; bulk upserts when
    # indexing (larger batches, so a longer limit).
    qdrant_timeout_seconds: int = 30
    qdrant_index_timeout_seconds: int = 60

    # Retrieval (the values compared in results/EXPERIMENTS.md, "Retrieval" and "Decisions").
    search_candidates: int = 20  # per list (dense, sparse) and passed to the reranker
    # Rerank pool: general hybrid hits + hybrid hits among regulations only (+ pinned ids).
    rerank_general: int = 12
    rerank_regulation: int = 8
    rerank_max_pinned: int = 4  # pinned chunks take places from rerank_general
    rrf_k: int = 60  # RRF constant: 1 / (k + rank)
    reranker_model: str = "BAAI/bge-reranker-v2-m3"
    reranker_max_length: int = 1024  # question + chunk with its context line
    reranker_batch_size: int = 8
    # int8 dynamic quantization of the reranker's linear layers: ~2.5x faster on this CPU,
    # small score changes. On by default: the evaluated pipeline (retrieval, answers and
    # latency results) uses it; false loads the full-precision model.
    reranker_int8: bool = True
    # torch threads for query-time models: the physical cores (4 on the development CPU).
    torch_threads: int = 4

    # Answers. Refusal is the generator's (prompt rule 6): reranker scores measure topical
    # relevance, not answerability, so no score threshold is used (near-miss out-of-corpus
    # questions score up to 0.977 on dev).
    answer_top_k: int = 5  # sources, chosen from the reranked search_candidates
    answer_max_per_doc: int = 2  # at most this many sources per document
    # Link following for an incident id written in the question: the rule for its
    # classification and the reporting section of the policy of the incident's unit
    # (found by unit code and topic) join the sources.
    incident_rule_major: str = "dora_rts_incident_reporting#art-5"  # time limits
    incident_rule_non_major: str = "dora#art-19"  # only major incidents must be reported
    incident_policy_topic: str = "ict_incident"
    incident_policy_section: int = 3  # "Reporting of major incidents" in that policy
    # Tokens (bge-m3 tokenizer) of the source texts given to the generator: each source's
    # context line + text. The header line of each source ("[S1] DORA, Art. 19 (dora, en)",
    # about 20 tokens) and the system prompt are not counted.
    context_budget_tokens: int = 1500
    # Citation following: the article cited by the top-ranked source (its `references`)
    # that is most similar to the question joins the forced sources, outside the limit of
    # answer_max_per_doc. Adopted on dev 2026-12-02 (multi-hop source recall 0.563 ->
    # 0.688, no other category lower; results/ablations/2026-12-02_*_dev_citations.json).
    follow_citations: bool = True
    generator_max_tokens: int = 600

    # Queue, job status + answer cache (127.0.0.1 for the same reason as Qdrant)
    redis_url: str = "redis://127.0.0.1:6379/0"

    # LLMs, through OpenRouter (tests mock the client and never call it).
    # SecretStr hides the value when the settings object is printed or logged.
    openrouter_api_key: SecretStr = SecretStr("")
    openrouter_base_url: str = "https://openrouter.ai/api/v1"
    # The judge scores answers and writes evaluation questions. It is a different model
    # from the answer generator, so the generator never writes its own exam.
    judge_model: str = "google/gemini-3.1-flash-lite"
    # Answer generator, served by Mistral only (no fallback to another provider).
    generator_model: str = "mistralai/mistral-small-2603"
    generator_providers: list[str] = ["mistral"]
    llm_temperature: float = 0.0
    llm_reasoning_effort: str = "low"  # OpenRouter reasoning effort, for models that reason
    llm_timeout_seconds: float = 60.0
    llm_max_attempts: int = 3  # retries only on 429, 5xx and timeouts
    llm_backoff_seconds: float = 1.0  # first wait; doubled at each retry, with jitter
    llm_max_concurrency: int = 4
    llm_budget_usd: float = 1.0  # hard stop per run
    # Daily spend cap, counted in Redis so it survives a restart and resets by itself at
    # midnight UTC. The per-run budget above still applies: it stops a runaway script in one
    # sitting, this stops cumulative spend across runs and restarts. 0 turns the cap off.
    # Unreachable Redis fails open (the call goes through, uncounted), as the answer cache
    # does: the per-run budget is still a backstop, and a Redis hiccup should not take the
    # service down.
    # The query router and the counting route. Off turns the API back into the pipeline as
    # it was: no `route` in `done`, no aggregation event, nothing else changes.
    router_enabled: bool = True
    llm_daily_cap_usd: float = 5.0
    spend_prefix: str = "reglens:spend:"

    @property
    def llm_log_file(self) -> Path:
        """One line per LLM call (model, tokens, cost, latency, status). Git-ignored."""
        return self.data_dir / "logs" / "llm_calls.jsonl"

    @property
    def llm_cache_dir(self) -> Path:
        """Responses by request hash: a rerun after a crash pays only for missing calls."""
        return self.data_dir / "cache" / "llm"

    # Tracing (Langfuse Cloud, EU region): off unless both keys are set and a script turns
    # it on (reglens/observability/tracing.py). Observability only: answers never change.
    langfuse_public_key: SecretStr = SecretStr("")
    langfuse_secret_key: SecretStr = SecretStr("")
    langfuse_host: str = "https://cloud.langfuse.com"

    # API (reglens/api/): one time limit for a whole question (CPU reranking alone can take
    # 15-50 s on a laptop), the size of the answer chunks streamed after the check, and the
    # time limit of the Qdrant check in /api/v1/health.
    api_timeout_seconds: float = 120.0
    api_answer_chunk_words: int = 20
    api_health_timeout_seconds: float = 5.0
    # Browser origins allowed to call the API (CORS): the web interface, as a JSON list in
    # the environment. The browser reads the event stream directly, with no proxy between.
    api_allowed_origins: list[str] = ["http://localhost:3000", "http://127.0.0.1:3000"]
    # Tracing of API questions (masked question only), on when the Langfuse keys are set;
    # false turns it off. At shutdown, buffered traces are sent for at most this long.
    api_tracing: bool = True
    api_tracing_flush_seconds: float = 5.0
    # The LLM response cache (data/cache/llm) for API questions; false makes every API
    # generator call live (latency measurement). The evaluation scripts never read it.
    api_llm_cache: bool = True

    # Exact-match answer cache of the API (reglens/api/cache.py, Redis). A stored answer is
    # reused only for the same question (normalized writing) with the same acts, ids,
    # numbers, prompt, model, pipeline settings and corpus. Every Redis call has a time
    # limit; after a failure Redis is left alone for cache_retry_seconds and questions go
    # through the pipeline.
    cache_enabled: bool = True
    cache_ttl_seconds: int = 86_400  # 24 h
    cache_timeout_seconds: float = 0.2
    cache_retry_seconds: float = 30.0
    cache_prefix: str = "reglens:cache:"
    # Version of the indexed corpus, part of every cache key. Empty: a hash of the chunk
    # files of the main strategy, computed at startup (an image without them sets it).
    corpus_version: str = ""

    log_level: str = "INFO"


@lru_cache
def get_settings() -> Settings:
    """Return one shared Settings instance (read the environment only once)."""
    return Settings()
