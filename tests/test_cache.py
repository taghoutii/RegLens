"""Exact-match cache: the key (exact part, normalized question, versions), lookups, and
Redis failures (Redis faked; one integration test uses the local Redis when it runs)."""

import asyncio
import json
import time
from pathlib import Path
from typing import Any

import pytest
from redis.asyncio import Redis

from reglens.api.cache import (
    ExactCache,
    ExactKey,
    StoredAnswer,
    answer_version,
    corpus_version,
    normalized_question,
)
from reglens.api.schemas import SourceItem
from reglens.config import Settings

ALIASES = {"DORA": "dora", "2022/2554": "dora", "PSD2": "psd2", "2015/2366": "psd2",
           "RTS 2025/301": "dora_rts_incident_reporting", "2025/301": "dora_rts_incident_reporting",
           "EMD2": "emd2", "2009/110": "emd2", "SCA RTS": "psd2_rts_sca",
           "AI Act": "ai_act", "GDPR": "gdpr"}  # fmt: skip
KEY = ExactKey(ALIASES, "v1")
ANSWER = StoredAnswer(text="Within 4 hours [S1].", refused_by=None, grounded=True,
                      sources=[SourceItem(label="S1", id="dora#art-19", title="DORA, Art. 19",
                                          ref="DORA, Art. 19", text="Within 4 hours.",
                                          excerpt=False)],
                      pii_masked={})  # fmt: skip


def settings(**kw: Any) -> Settings:
    return Settings(_env_file=None, **kw)


def same(a: str, b: str, language_a: str = "en", language_b: str = "en") -> bool:
    """Same full key: a hit."""
    return KEY(a, language_a) == KEY(b, language_b)


def same_exact(a: str, b: str) -> bool:
    """Same exact part (acts, ids, numbers), whatever the wording."""
    return KEY.exact_part(a, "en") == KEY.exact_part(b, "en")


# ---------- the key: what hits ----------


def test_writing_differences_hit() -> None:
    q = "When is the initial notification due under DORA Art. 19?"
    assert same(q, "When is the initial notification due under DORA article 19?")
    assert same(q, "when is the INITIAL notification due under dora Article 19")  # case, "?"
    assert same(q, "  When is the initial   notification due\nunder DORA Art 19 ?")  # spacing
    assert same("What do DORA Arts. 19 and 20 require?", "What do DORA articles 19 and 20 require?")
    assert same("Que prévoit l'art. 19 de DORA ?", "Que prévoit l'article 19 de DORA?")


def test_the_normalized_question() -> None:
    assert normalized_question("Art. 19(4)?") == "article 19 4"
    assert normalized_question("ARTS.19 et 20") == "articles 19 et 20"
    assert normalized_question("l'Article 13 — MiCA") == "l article 13 mica"
    assert normalized_question("a smart start") == "a smart start"  # "art" inside words kept


# ---------- the key: what misses ----------


def test_a_reworded_question_misses() -> None:
    assert not same(
        "When is the initial notification due under DORA Art. 19?",
        "Under DORA Art. 19, by when must the initial notification be sent?",
    )


def test_a_single_word_swap_misses() -> None:
    # the held-out pairs that semantic matching let through
    dpia = (
        "Does the AI Act's fundamental rights impact assessment for our high-risk "
        "credit-scoring AI system replace the GDPR data protection impact assessment we "
        "already carry out, and what must that data protection impact assessment contain?"
    )
    fria = dpia.replace(
        "what must that data protection impact assessment contain",
        "what must the fundamental rights impact assessment contain",
    )
    assert not same(dpia, fria)
    assert not same(
        "SCA for recurring payments of the same amount to the same payee?",
        "SCA for recurring payments of varying amounts to the same payee?",
    )


def test_another_article_act_id_date_amount_or_language_misses() -> None:
    assert not same("What does DORA Art. 19 require?", "What does DORA Art. 20 require?")
    assert not same("DORA Art. 19(1)", "DORA Art. 19(4)")
    assert not same("What does Art. 10 of DORA say?", "What does Art. 10 of PSD2 say?")
    assert not same("Was INC-0010 reported on time?", "Was INC-0011 reported on time?")
    assert not same("Incidents on 2025-03-15?", "Incidents on 2025-03-16?")
    assert not same("Contactless payments up to EUR 50?", "Contactless payments up to EUR 30?")
    assert not same("When is the report due?", "When is the report due?", "en", "fr")


# ---------- the exact part ----------


def test_an_act_number_goes_to_the_act_not_to_the_numbers() -> None:
    assert same_exact(
        "When is the initial notification due under DORA Art. 19?",
        "When is the initial notification due under Regulation (EU) 2022/2554 Art. 19?",
    )
    assert same_exact(
        "What does PSD2 Article 10 require?",
        "What does Article 10 of Directive (EU) 2015/2366 require?",
    )
    assert same_exact(
        "What does Article 7 of Directive 2009/110/EC require?", "What does EMD2 Art. 7 require?"
    )  # old-style number, suffix dropped
    parts = KEY.parts("Article 19 of Regulation (EU) 2022/2554", "en")
    assert parts["acts"] == ["dora"] and parts["numbers"] == ["19"]
    # the longest alias wins: "RTS 2025/301" is not read as "2025/301" plus "RTS"
    assert KEY.parts("RTS 2025/301 Art. 5", "en")["acts"] == ["dora_rts_incident_reporting"]


def test_the_exact_part_separates_paragraphs_points_ids_and_dates() -> None:
    assert not same_exact("SCA RTS Art. 4(3)(b)", "SCA RTS Art. 4(3)(d)")
    assert not same_exact("SCA RTS Art. 4(3)", "SCA RTS Art. 3(4)")
    assert not same_exact("Is PRV-003 critical?", "Is PRV-004 critical?")
    assert not same_exact("Rules for BU-PAY?", "Rules for BU-LEN?")
    assert not same_exact("Incidents on 15 March?", "Incidents on 15 April?")
    assert not same_exact("What does Annex I contain?", "What does Annex II contain?")
    assert same_exact("Was inc-0010 reported within four hours?", "Was INC-0010 reported in 4 h?")
    assert same_exact("Incidents on 15/03/2025?", "Incidents on 15 March 2025?")


def test_a_month_word_alone_is_not_a_month() -> None:
    assert KEY.parts("When may a firm notify?", "en")["numbers"] == []
    assert KEY.parts("Incidents in May 2025?", "en")["numbers"] == ["2025", "month:5"]


# ---------- versions ----------


def test_the_version_is_part_of_the_key() -> None:
    q = "When is the DORA Art. 19 notification due?"
    assert ExactKey(ALIASES, "v1")(q, "en") != ExactKey(ALIASES, "v2")(q, "en")


def test_the_answer_version_follows_the_prompt_the_model_the_settings_and_the_corpus() -> None:
    base = answer_version(settings(), "c1", "p1")
    assert base == answer_version(settings(), "c1", "p1")
    assert base != answer_version(settings(), "c2", "p1")
    assert base != answer_version(settings(), "c1", "p2")
    assert base != answer_version(settings(generator_model="other/model"), "c1", "p1")
    assert base != answer_version(settings(answer_top_k=4), "c1", "p1")
    assert base == answer_version(settings(cache_ttl_seconds=60), "c1", "p1")  # not an answer


def test_the_corpus_version_hashes_the_chunk_files_or_comes_from_the_setting(
    tmp_path: Path,
) -> None:
    folder = tmp_path / "processed" / "chunks" / "structure_semantic"
    folder.mkdir(parents=True)
    with pytest.raises(FileNotFoundError):
        corpus_version(settings(data_dir=tmp_path))
    (folder / "dora__en.jsonl").write_text('{"text": "a"}\n', encoding="utf-8")
    first = corpus_version(settings(data_dir=tmp_path))
    (folder / "dora__en.jsonl").write_text('{"text": "b"}\n', encoding="utf-8")
    assert corpus_version(settings(data_dir=tmp_path)) != first
    assert corpus_version(settings(data_dir=tmp_path, corpus_version="release-7")) == "release-7"


# ---------- lookups and Redis failures (Redis faked) ----------


class FakeRedis:
    """A dict with GET / SET (the TTL is recorded, not applied)."""

    def __init__(self) -> None:
        self.data: dict[str, Any] = {}
        self.ttl: dict[str, int] = {}

    async def get(self, name: str) -> Any:
        return self.data.get(name)

    async def set(self, name: str, value: str, ex: int) -> bool:
        self.data[name], self.ttl[name] = value.encode(), ex
        return True


class DownRedis:
    """Every call fails, as with Redis stopped."""

    def __init__(self) -> None:
        self.calls = 0

    async def get(self, name: str) -> Any:
        self.calls += 1
        raise ConnectionError("refused")

    async def set(self, name: str, value: str, ex: int) -> bool:
        self.calls += 1
        raise ConnectionError("refused")

    async def ping(self) -> bool:
        raise ConnectionError("refused")

    async def aclose(self) -> None:
        raise ConnectionError("refused")


def test_a_stored_answer_hits_with_the_same_key_only() -> None:
    redis = FakeRedis()
    cache = ExactCache(redis, settings(cache_ttl_seconds=60), KEY)

    async def run() -> None:
        key = cache.key("When is the DORA Art. 19 notification due?", "en")
        assert (await cache.lookup(key)).state == "miss"
        assert await cache.store(key, "When is the DORA Art. 19 notification due?", ANSWER)
        hit = await cache.lookup(cache.key("when is the dora article 19 notification due", "en"))
        assert hit.state == "hit" and hit.answer == ANSWER and hit.age_s is not None
        assert (await cache.lookup(cache.key("When is the DORA Art. 20 notification due?",
                                             "en"))).state == "miss"  # fmt: skip
        assert list(redis.ttl.values()) == [60]
        stored = json.loads(next(iter(redis.data.values())))
        assert set(stored) == {"question", "answer", "created"}  # masked data only

    asyncio.run(run())


def test_an_unreadable_entry_is_a_miss() -> None:
    redis = FakeRedis()
    redis.data["reglens:cache:k"] = b"{not json"
    assert asyncio.run(ExactCache(redis, settings(), KEY).lookup("k")).state == "miss"


def test_an_entry_stored_without_the_passages_is_a_miss() -> None:
    old = ANSWER.model_dump()
    for source in old["sources"]:
        del source["text"], source["excerpt"]
    redis = FakeRedis()
    redis.data["reglens:cache:k"] = json.dumps({"question": "q", "answer": old, "created": 0})\
        .encode()  # fmt: skip
    assert asyncio.run(ExactCache(redis, settings(), KEY).lookup("k")).state == "miss"


def test_redis_down_means_cache_off_never_an_exception_and_a_pause() -> None:
    redis = DownRedis()
    cache = ExactCache(redis, settings(cache_retry_seconds=60), KEY)

    async def run() -> None:
        assert (await cache.lookup("k")).state == "off"
        calls = redis.calls
        assert (await cache.lookup("k")).state == "off"
        assert await cache.store("k", "q", ANSWER) is False
        assert redis.calls == calls  # Redis left alone during the pause
        assert await cache.reachable() is False
        await cache.aclose()  # a failing close is only logged

    asyncio.run(run())


def test_a_slow_redis_is_cut_by_the_time_limit() -> None:
    class SlowRedis(FakeRedis):
        async def get(self, name: str) -> Any:
            await asyncio.sleep(2)

    cache = ExactCache(SlowRedis(), settings(cache_timeout_seconds=0.05), KEY)
    t0 = time.perf_counter()
    assert asyncio.run(cache.lookup("k")).state == "off"
    assert time.perf_counter() - t0 < 1


# ---------- the real Redis (integration) ----------


@pytest.mark.integration
def test_store_lookup_and_expiry_on_the_local_redis() -> None:
    s = settings(cache_prefix="reglens:cache-test:", cache_ttl_seconds=30)

    async def run() -> None:
        redis: Any = Redis.from_url(s.redis_url, socket_timeout=1, socket_connect_timeout=1)
        try:
            await redis.ping()
        except Exception:
            pytest.skip("local Redis not running")
        try:
            cache = ExactCache(redis, s, KEY)
            key = cache.key("When is the DORA Art. 19 notification due?", "en")
            assert (await cache.lookup(key)).state == "miss"
            assert await cache.store(key, "q", ANSWER)
            hit = await cache.lookup(cache.key("when is the DORA article 19 notification due",
                                               "en"))  # fmt: skip
            assert hit.state == "hit" and hit.answer == ANSWER
            assert 0 < await redis.ttl(s.cache_prefix + key) <= 30
        finally:
            async for k in redis.scan_iter(match=s.cache_prefix + "*"):
                await redis.delete(k)
            await redis.aclose()

    asyncio.run(run())
