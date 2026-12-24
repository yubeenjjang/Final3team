"""Rule agents and a bounded, in-process fixture for the local latency trials."""

import asyncio
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from time import perf_counter
from typing import Literal

from api.healing.metrics import percentile

LATENCY_SCENARIOS = frozenset({"DEMO_D1", "DEMO_F1"})
LATENCY_WINDOW_S = 4
USER_LIMIT_MS = 350
DB_LIMIT_MS = 250
SAMPLES = 4
Phase = Literal["normal", "warning", "fault"]
Cause = Literal["user_queue", "database"]
Action = Literal["alternate_local_worker", "verified_local_cache"]
Outcome = tuple[str, ...]
STRATEGIES: dict[Cause, Action] = {
    "user_queue": "alternate_local_worker",
    "database": "verified_local_cache",
}


@dataclass(frozen=True)
class Observation:
    user_ms: list[float]
    db_ms: list[float]
    outcomes: list[Outcome]

    @property
    def user_p95(self) -> float:
        return percentile(self.user_ms, .95) or 0

    @property
    def db_p95(self) -> float:
        return percentile(self.db_ms, .95) or 0


def diagnose_latency(windows: list[Observation]) -> Cause | None:
    """Diagnose only after two windows agree on the same observed cause."""
    if len(windows) < 2:
        return None
    recent = windows[-2:]
    if not all(window.user_p95 > USER_LIMIT_MS for window in recent):
        return None
    if all(window.db_p95 > DB_LIMIT_MS for window in recent):
        return "database"
    if all(window.db_p95 <= DB_LIMIT_MS for window in recent):
        return "user_queue"
    return None


def choose_latency_recovery(cause: Cause, *, cache_ready: bool) -> Action | None:
    if cause == "database" and not cache_ready:
        return None
    return STRATEGIES[cause]


def verify_latency(window: Observation, expected: Outcome, *, verify_db: bool) -> bool:
    return (
        len(window.outcomes) == SAMPLES
        and all(result == expected for result in window.outcomes)
        and window.user_p95 <= USER_LIMIT_MS
        and (not verify_db or window.db_p95 <= DB_LIMIT_MS)
    )


class LatencySandbox:
    """All latency and responses belong to this fixture. No network or DB is used."""

    def __init__(self, scenario: str, database_query: Callable[[float], Awaitable[Outcome]] | None = None) -> None:
        if scenario not in LATENCY_SCENARIOS:
            raise ValueError("Unsupported local latency scenario")
        self.expected = ("family_relaxed",) if scenario == "DEMO_F1" else ("격리 챗봇 응답",)
        self._is_database = scenario == "DEMO_F1"
        self._cache: Outcome | None = None
        self._database_query = database_query if self._is_database else None

    @property
    def cache_ready(self) -> bool:
        return self._cache == self.expected

    async def observe(self, phase: Phase, action: Action | None = None) -> Observation:
        delay = {"normal": 0, "warning": .16, "fault": .52}[phase]
        db_delay = .025 + (delay if self._is_database else 0)
        queue_delay = delay if not self._is_database and action != "alternate_local_worker" else 0

        async def database_probe() -> tuple[Outcome, float]:
            start = perf_counter()
            if self._database_query is None:
                await asyncio.sleep(db_delay)
                result = self.expected
            else:
                result = await self._database_query(delay)
            return result, (perf_counter() - start) * 1000

        async def request() -> tuple[Outcome, float]:
            start = perf_counter()
            await asyncio.sleep(.055 + queue_delay)
            if action == "verified_local_cache" and self._cache is not None:
                result = self._cache
            else:
                result, _ = await database_probe()
            return result, (perf_counter() - start) * 1000

        # The direct DB probe remains independent even when the fixture serves cache.
        requests, probes = await asyncio.gather(
            asyncio.gather(*(request() for _ in range(SAMPLES))),
            asyncio.gather(*(database_probe() for _ in range(SAMPLES))),
        )
        outcomes, user_ms = zip(*requests)
        if phase == "normal" and action is None and all(result == self.expected for result in outcomes):
            self._cache = outcomes[0]
        return Observation(list(user_ms), [ms for _, ms in probes], list(outcomes))
