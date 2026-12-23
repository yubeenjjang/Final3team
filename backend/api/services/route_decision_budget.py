"""Request-scoped cooperative deadline for the existing crowd calculation."""

from contextlib import contextmanager
from contextvars import ContextVar
from time import monotonic

_deadline: ContextVar[float | None] = ContextVar("route_decision_deadline", default=None)


@contextmanager
def decision_budget(deadline: float):
    token = _deadline.set(deadline)
    try:
        yield
    finally:
        _deadline.reset(token)


def checkpoint() -> None:
    deadline = _deadline.get()
    if deadline is not None and monotonic() >= deadline:
        raise TimeoutError("crowd_decision_budget_exhausted")


def remaining_seconds() -> float:
    deadline = _deadline.get()
    return float("inf") if deadline is None else max(0.0, deadline - monotonic())
