"""Stand-ins for the Langfuse client, shared by the tracing and API tests."""

from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any


class FakeObservation:
    def __init__(self, record: dict[str, Any]) -> None:
        self.record = record

    def update(self, **fields: Any) -> None:
        self.record.setdefault("updates", []).append(fields)


class FakeLangfuse:
    """Records observations and scores instead of sending them."""

    def __init__(self) -> None:
        self.observations: list[dict[str, Any]] = []
        self.scores: dict[str, Any] = {}
        self.flushed = 0

    @contextmanager
    def start_as_current_observation(self, **fields: Any) -> Iterator[FakeObservation]:
        record = dict(fields)
        self.observations.append(record)
        yield FakeObservation(record)

    def score_current_trace(self, *, name: str, value: Any, data_type: str) -> None:
        self.scores[name] = value

    def flush(self) -> None:
        self.flushed += 1

    def names(self) -> list[str]:
        return [o["name"] for o in self.observations]


class BrokenLangfuse(FakeLangfuse):
    """Every tracing call fails."""

    def start_as_current_observation(self, **fields: Any) -> Any:
        raise RuntimeError("network down")

    def score_current_trace(self, **_: Any) -> None:
        raise RuntimeError("network down")
