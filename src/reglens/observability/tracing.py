"""Tracing with Langfuse: observability only, the traced code behaves the same with it off.

Off by default. A script turns it on with `init(settings)`, which does nothing when a
Langfuse key is missing (tests and CI run without keys and without network).

- `trace(name, ...)` opens a trace named "reglens-<name>" (one per question); inside an
  open trace it is a child span.
- `attributes(...)` names the traces started inside it by other code (e.g. the root span
  of a Langfuse experiment item), so no trace is left without a name.
- `span(...)` and `generation(...)` record a child observation only inside an open trace,
  so retrieval code called outside a trace (e.g. retrieval evaluation) sends nothing.
- Every Langfuse call is guarded: an error is logged as a warning and never raised. The
  traced code's own exceptions pass through unchanged (marked on the observation).
- `overhead_seconds()` is the time spent in tracing calls (export runs in a background
  thread of the Langfuse client; `flush()` waits for it and is counted too).

Sources are recorded as ids and titles, never their full text.
"""

import logging
import time
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from types import TracebackType
from typing import Any, Literal

from reglens.config import Settings

logger = logging.getLogger(__name__)

_client: Any = None  # a langfuse.Langfuse, or a test double with the same methods
_in_trace: ContextVar[bool] = ContextVar("reglens_in_trace", default=False)
_overhead = [0.0]
TRACE_PREFIX = "reglens-"


def init(settings: Settings, client: Any = None) -> bool:
    """Turn tracing on (True) when both keys are set, or with `client` (tests). Never
    raises: a client that cannot be built leaves tracing off."""
    global _client
    if client is not None:
        _client = client
        return True
    public = settings.langfuse_public_key.get_secret_value()
    secret = settings.langfuse_secret_key.get_secret_value()
    if not (public and secret):
        return False
    try:
        from langfuse import Langfuse

        _client = Langfuse(public_key=public, secret_key=secret, base_url=settings.langfuse_host)
    except Exception as e:  # never stop a run because tracing cannot start
        logger.warning("tracing off: Langfuse client not created (%s)", type(e).__name__)
        _client = None
    return _client is not None


def enabled() -> bool:
    return _client is not None


def client() -> Any:
    """The Langfuse client (None when tracing is off), for datasets and experiments."""
    return _client


def reset() -> None:
    """Turn tracing off (tests)."""
    global _client
    _client = None
    _overhead[0] = 0.0


def overhead_seconds() -> float:
    return _overhead[0]


@contextmanager
def _timed() -> Iterator[None]:
    t0 = time.perf_counter()
    try:
        yield
    finally:
        _overhead[0] += time.perf_counter() - t0


def _warn(what: str, e: Exception) -> None:
    logger.warning("tracing: %s failed (%s: %s)", what, type(e).__name__, str(e)[:200])


class Observation:
    """A recorded observation, or a stand-in that records nothing (`live` is False)."""

    def __init__(self, obs: Any = None) -> None:
        self._obs = obs

    @property
    def live(self) -> bool:
        return self._obs is not None

    def update(self, **fields: Any) -> None:
        if self._obs is None:
            return
        with _timed():
            try:
                self._obs.update(**fields)
            except Exception as e:
                _warn("update", e)


class _Observe:
    """Context manager around `start_as_current_observation` that never raises itself."""

    def __init__(self, name: str, *, root: bool, as_type: str = "span",
                 metadata: dict[str, str] | None = None, **fields: Any) -> None:  # fmt: skip
        self.name, self.root, self.as_type = name, root, as_type
        self.metadata, self.fields = metadata, fields
        self._cms: list[Any] = []
        self._token: Any = None
        self.obs = Observation()

    def __enter__(self) -> Observation:
        if _client is None or (not self.root and not _in_trace.get()):
            return self.obs
        with _timed():
            try:
                cm = _client.start_as_current_observation(
                    name=self.name, as_type=self.as_type, metadata=self.metadata, **self.fields
                )
                self.obs = Observation(cm.__enter__())
                self._cms.append(cm)
                if self.root and not _in_trace.get():
                    from langfuse import propagate_attributes

                    attrs = propagate_attributes(trace_name=TRACE_PREFIX + self.name,
                                                 metadata=self.metadata)  # fmt: skip
                    attrs.__enter__()
                    self._cms.append(attrs)
                self._token = _in_trace.set(True)
            except Exception as e:
                _warn(f"start {self.name}", e)
                self._close()
                self.obs = Observation()
        return self.obs

    def __exit__(self, exc_type: type[BaseException] | None, exc: BaseException | None,
                 tb: TracebackType | None) -> Literal[False]:  # fmt: skip
        if self.obs.live and exc is not None:
            self.obs.update(level="ERROR", status_message=f"{type(exc).__name__}: {exc}"[:300])
        with _timed():
            self._close()
        return False  # the traced code's exception, if any, goes on unchanged

    def _close(self) -> None:
        if self._token is not None:
            _in_trace.reset(self._token)
            self._token = None
        while self._cms:
            cm = self._cms.pop()
            try:
                cm.__exit__(None, None, None)
            except Exception as e:
                _warn(f"end {self.name}", e)


def trace(name: str, *, metadata: dict[str, str] | None = None, **fields: Any) -> _Observe:
    """A trace named "reglens-<name>" (`metadata`: trace-level string values); a child span
    inside an open trace."""
    return _Observe(name, root=True, metadata=metadata, **fields)


@contextmanager
def attributes(name: str, *, metadata: dict[str, str] | None = None) -> Iterator[None]:
    """Trace name "reglens-<name>" and `metadata` for every span started inside (in this
    context and contexts copied from it, e.g. `asyncio.to_thread`); does nothing when
    tracing is off or fails."""
    cm: Any = None
    if _client is not None:
        with _timed():
            try:
                from langfuse import propagate_attributes

                cm = propagate_attributes(trace_name=TRACE_PREFIX + name, metadata=metadata)
                cm.__enter__()
            except Exception as e:
                _warn("trace attributes", e)
                cm = None
    try:
        yield
    finally:
        if cm is not None:
            with _timed():
                try:
                    cm.__exit__(None, None, None)
                except Exception as e:
                    _warn("trace attributes", e)


def span(name: str, **fields: Any) -> _Observe:
    """A child span (input=, output=, metadata=...); records nothing outside a trace."""
    return _Observe(name, root=False, **fields)


def generation(name: str, **fields: Any) -> _Observe:
    """A child LLM-call observation (model=, input=...); records nothing outside a trace."""
    return _Observe(name, root=False, as_type="generation", **fields)


def score_trace(name: str, value: float | str) -> None:
    """A score on the open trace: numeric, or categorical for a string value."""
    if _client is None or not _in_trace.get():
        return
    with _timed():
        try:
            _client.score_current_trace(name=name, value=value,
                                        data_type="CATEGORICAL" if isinstance(value, str)
                                        else "NUMERIC")  # fmt: skip
        except Exception as e:
            _warn(f"score {name}", e)


def flush() -> None:
    """Send what is buffered; call at the end of every script that traces."""
    if _client is None:
        return
    with _timed():
        try:
            _client.flush()
        except Exception as e:
            _warn("flush", e)
