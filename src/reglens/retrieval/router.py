"""Which kind of question is this, decided before retrieval and without an LLM.

The pipeline answers every question the same way: hybrid search, rerank, expand, generate.
Most kinds of question are well served by that, but a counting question is not — one
incident is one chunk, so counting 47 of them means retrieving 47 chunks and tallying them
in prose, while five sources are sent. Those are answered from a relational copy of the
records instead (`reglens.aggregation`), and something has to decide which path a question
takes.

The decision is a dot product. Each route has example questions; their dense vectors are
averaged into a centroid, and a question goes to the nearest centroid. bge-m3 returns
normalised vectors, so cosine similarity is the dot product itself, and the question's
vector already exists because dense search needs it: routing adds no embedding call and no
model.

Mis-routing is deliberately cheap. Every route but `aggregation` takes the path the pipeline
already takes, so confusing `factual` with `multi_hop` changes nothing today; the label is
there for per-route handling later. Only `aggregation` switches paths, so it has to clear a
wider margin than the others (`AGGREGATION_MARGIN`): a question wrongly sent there would be
answered with a count it never asked for, while a counting question wrongly left on the
retrieval route simply gets today's behaviour. The asymmetry is the point — an uncertain
router should fall back to what already works.

Examples are **never** taken from the test split. The six question kinds take theirs from the
dev half of the golden set, whose `category` field is the route name; `aggregation` has its
own, since the golden set contains no counting questions.
"""

import logging
import math
from collections.abc import Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass

logger = logging.getLogger("reglens.retrieval.router")

# The six kinds in the golden set, plus the one it does not contain.
RETRIEVAL_ROUTES = ("factual", "logs", "multi_hop", "out_of_corpus", "policy_compliance",
                    "register")  # fmt: skip
AGGREGATION = "aggregation"
ROUTES = (*RETRIEVAL_ROUTES, AGGREGATION)

# How far ahead of the runner-up the winner must be. Below it the question keeps the
# retrieval route: a route that cannot be told apart is not worth acting on.
MIN_MARGIN = 0.02
# Leaving the retrieval path costs more than staying on it, so it asks for more.
AGGREGATION_MARGIN = 0.06
DEFAULT_ROUTE = "factual"


@dataclass(frozen=True)
class Decision:
    """`route` is what the question is handled as, `nearest` what actually scored highest.

    They differ when the winner did not clear its margin: `route` is then the fallback and
    `confident` is False. Both are reported so a measurement can separate "classified wrong"
    from "refused to classify".
    """

    route: str
    nearest: str
    score: float
    margin: float
    confident: bool


def centroid(vectors: Sequence[Sequence[float]]) -> list[float]:
    """Mean of the vectors, normalised back to unit length so the dot product stays a cosine."""
    if not vectors:
        raise ValueError("a route needs at least one example")
    width = len(vectors[0])
    total = [0.0] * width
    for v in vectors:
        if len(v) != width:
            raise ValueError(f"example vectors differ in width: {len(v)} and {width}")
        for i, x in enumerate(v):
            total[i] += x
    norm = math.sqrt(sum(x * x for x in total))
    if norm == 0.0:  # examples that cancel out exactly: no direction to point in
        raise ValueError("the examples of a route average to the zero vector")
    return [x / norm for x in total]


class Router:
    def __init__(self, centroids: Mapping[str, Sequence[float]], *,
                 min_margin: float = MIN_MARGIN,
                 aggregation_margin: float = AGGREGATION_MARGIN,
                 default: str = DEFAULT_ROUTE) -> None:  # fmt: skip
        if not centroids:
            raise ValueError("no routes")
        if default not in centroids:
            raise ValueError(f"the default route {default!r} has no centroid")
        self.centroids = dict(centroids)
        self.min_margin = min_margin
        self.aggregation_margin = aggregation_margin
        self.default = default

    @classmethod
    def build(
        cls,
        examples: Mapping[str, Sequence[str]],
        encode: Callable[[str], Sequence[float]],
        **kwargs: float | str,
    ) -> "Router":
        """Embed the examples and average them. `encode` returns one normalised vector."""
        centroids = {route: centroid([encode(text) for text in texts])
                     for route, texts in examples.items() if texts}  # fmt: skip
        thin = [r for r, t in examples.items() if 0 < len(t) < 5]
        if thin:
            logger.info("routes with fewer than 5 examples: %s", ", ".join(sorted(thin)))
        return cls(centroids, **kwargs)  # type: ignore[arg-type]

    def scores(self, vector: Sequence[float]) -> dict[str, float]:
        """Cosine of the question against every route centroid."""
        return {route: sum(a * b for a, b in zip(vector, c, strict=True))
                for route, c in self.centroids.items()}  # fmt: skip

    def decide(self, vector: Sequence[float]) -> Decision:
        ranked = sorted(self.scores(vector).items(), key=lambda kv: kv[1], reverse=True)
        (best, score), (_, second) = ranked[0], (ranked[1] if len(ranked) > 1 else ("", 0.0))
        margin = score - second
        needed = self.aggregation_margin if best == AGGREGATION else self.min_margin
        if margin < needed:
            return Decision(self.default, best, score, margin, confident=False)
        return Decision(best, best, score, margin, confident=True)


def group_examples(
    labelled: Iterable[tuple[str, str]], extra: Mapping[str, Sequence[str]] | None = None
) -> dict[str, list[str]]:
    """Examples per route, from (route, question) pairs plus any written by hand.

    Takes pairs rather than golden-set objects so that routing does not depend on the
    evaluation package: the six question kinds come from the dev half of questions.yaml,
    where `category` is already the route name, and `extra` carries the routes the golden set
    has none of. A route named by neither ends up with no examples and no centroid, which
    `Router.build` skips: a route nobody gave an example for cannot be chosen, which is the
    right failure.
    """
    grouped: dict[str, list[str]] = {}
    for route, text in labelled:
        grouped.setdefault(route, []).append(text)
    for route, texts in (extra or {}).items():
        grouped.setdefault(route, []).extend(texts)
    return grouped
