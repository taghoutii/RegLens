"""The query router: nearest route centroid, and when it refuses to decide.

Synthetic unit vectors, no embedding model: what is under test is the decision rule, in
particular that leaving the retrieval path asks for a wider margin than staying on it.
"""

import math

import pytest

from reglens.retrieval.router import (
    AGGREGATION,
    Decision,
    Router,
    centroid,
)


def unit(*xs: float) -> list[float]:
    norm = math.sqrt(sum(x * x for x in xs))
    return [x / norm for x in xs]


X, Y, Z = unit(1, 0, 0), unit(0, 1, 0), unit(0, 0, 1)


def test_a_centroid_is_the_mean_brought_back_to_unit_length() -> None:
    c = centroid([X, Y])
    assert c == pytest.approx(unit(1, 1, 0))
    assert math.sqrt(sum(v * v for v in c)) == pytest.approx(1.0)


def test_one_example_is_its_own_centroid() -> None:
    assert centroid([X]) == pytest.approx(X)


def test_a_route_needs_an_example() -> None:
    with pytest.raises(ValueError, match="at least one example"):
        centroid([])


def test_examples_of_different_widths_are_refused() -> None:
    with pytest.raises(ValueError, match="differ in width"):
        centroid([[1.0, 0.0], [0.0, 1.0, 0.0]])


def test_examples_that_cancel_out_are_refused() -> None:
    """Opposite examples average to nothing: there is no direction to compare against."""
    with pytest.raises(ValueError, match="zero vector"):
        centroid([X, [-1.0, 0.0, 0.0]])


def router(**kwargs: float | str) -> Router:
    return Router({"factual": X, "register": Y, AGGREGATION: Z}, **kwargs)  # type: ignore[arg-type]


def test_a_question_goes_to_the_nearest_centroid() -> None:
    d = router().decide(Y)
    assert d.route == "register"
    assert d.confident and d.score == pytest.approx(1.0)


def test_a_question_between_two_routes_keeps_the_retrieval_route() -> None:
    """Halfway between factual and register: the winner is arbitrary, so nothing is acted on."""
    d = router().decide(unit(1, 1, 0))
    assert d.route == "factual"  # the default
    assert not d.confident
    assert d.margin == pytest.approx(0.0, abs=1e-9)


def test_the_nearest_route_is_reported_even_when_it_is_not_acted_on() -> None:
    """A measurement has to tell "classified wrong" from "refused to classify"."""
    d = router(default="register").decide(unit(1, 0.99, 0))
    assert d.route == "register" and d.nearest == "factual" and not d.confident


def test_leaving_the_retrieval_path_asks_for_a_wider_margin() -> None:
    """A margin that is enough for an ordinary route is not enough for aggregation."""
    vector = unit(0.0, 1.0, 1.04)  # aggregation ahead of register, but not by much
    ordinary = router(min_margin=0.0, aggregation_margin=0.0).decide(vector)
    assert ordinary.route == AGGREGATION
    guarded = router(min_margin=0.02, aggregation_margin=0.5).decide(vector)
    assert guarded.nearest == AGGREGATION and guarded.route == "factual"
    assert not guarded.confident


def test_a_clear_counting_question_does_reach_aggregation() -> None:
    d = router().decide(Z)
    assert d.route == AGGREGATION and d.confident


def test_build_embeds_the_examples_of_each_route() -> None:
    vectors = {"count them": Z, "what does it say": X, "another article": X}
    built = Router.build({"factual": ["what does it say", "another article"],
                          AGGREGATION: ["count them"]},
                         encode=lambda text: vectors[text])  # fmt: skip
    assert set(built.centroids) == {"factual", AGGREGATION}
    assert built.centroids["factual"] == pytest.approx(X)


def test_build_skips_a_route_with_no_examples() -> None:
    built = Router.build({"factual": ["a"], "register": []}, encode=lambda _: X)
    assert set(built.centroids) == {"factual"}


def test_a_router_needs_its_default_route() -> None:
    with pytest.raises(ValueError, match="default route"):
        Router({"register": Y}, default="factual")


def test_the_decision_is_a_frozen_record() -> None:
    d = Decision("factual", "factual", 1.0, 0.5, True)
    with pytest.raises(AttributeError):
        d.route = "register"  # type: ignore[misc]
