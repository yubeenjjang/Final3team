import asyncio
import itertools

from api.healing import metrics


def event_rows(start, count, latencies):
    rows = {}
    for i, elapsed in zip(range(count), itertools.cycle(latencies)):
        request = f"r{i}"
        rows[f"{request}:offer:1"] = {"at": start}
        rows[f"{request}:response:2"] = {"status": 202, "ms": 10}
        rows[f"{request}:start:3"] = {"at": start + .1}
        rows[f"{request}:execution:4"] = {}
        rows[f"{request}:upstream:5"] = {"ms": 8}
        rows[f"{request}:internal:6"] = {"ms": 2}
        rows[f"{request}:finish:7"] = {
            "at": start + elapsed / 1000, "ms": elapsed, "valid": True,
            "key": f"v2:r{i}", "status": "ready", "source": "fresh",
        }
    return rows


def test_cohort_counts_valid_paths_not_202_and_keeps_unobserved_queue_null():
    start = 100
    rows = event_rows(start, 2, [1000, 10_001])
    rows.update({
        "r2:offer:1": {"at": start}, "r2:response:2": {"status": 429, "ms": 1},
        "r3:offer:1": {"at": start}, "r3:response:2": {"status": 503, "ms": 1},
        "r4:offer:1": {"at": start}, "r4:response:2": {"status": 202, "ms": 1},
    })
    aggregate = metrics.aggregate(start, rows, [])
    item = aggregate.metric
    assert (item.offered_requests, item.accepted_count, item.valid_completed_count) == (5, 3, 1)
    assert (item.rejections, item.errors, item.timeouts) == (1, 1, 2)
    assert (item.backend_execution_count, item.inflight_max) == (2, 2)
    assert (item.internal_p95_ms, item.upstream_p95_ms) == (2, 8)
    assert item.queue_depth_max is item.duplicate_ratio is None
    assert aggregate.samples == [1000]


def test_partial_rows_leave_a_gap_and_prior_work_counts_toward_peak():
    prior = event_rows(90, 1, [9000])
    prior["r0:start:3"]["at"] = 98
    prior["r0:finish:7"]["at"] = 102
    now = event_rows(100, 1, [800])
    assert metrics.aggregate(100, now, [prior]).metric.inflight_max == 2
    assert metrics.aggregate(100, {"r:offer:1": {"at": 100}}, []) is None
    assert metrics.aggregate(100, {**now, "lost": True}, []) is None


def test_raw_p95_is_not_an_average_and_sustained_rule_latches_until_clear():
    # Two small windows have no bearing on the upper tail of the larger window.
    windows = [{"samples": [100] * 2}, {"samples": [100] * 2}, {"samples": [4500] * 26}]
    state = {}
    for end in (130, 140, 150):
        state, outcome = metrics.detect(windows, end, 3000, state)
        assert outcome is None
    state, outcome = metrics.detect(windows, 160, 3000, state)
    assert outcome.p95_ms == 4500
    assert outcome.sample_count == 30
    assert outcome.threshold_exceeded_for_s == 30
    assert (outcome.from_at.timestamp(), outcome.to_at.timestamp()) == (130, 160)
    state, outcome = metrics.detect(windows, 170, 3000, state)
    assert outcome is None and state["active"]
    state, outcome = metrics.detect([*windows[:2], None], 180, 3000, state)
    assert outcome is None and state["active"]
    normal = [{"samples": [100] * 10}] * 3
    state, outcome = metrics.detect(normal, 190, 3000, state)
    assert outcome is None and not state["active"]


def test_insufficient_sample_or_nonconsecutive_windows_restart_duration():
    low = [{"samples": [4500] * 9}] * 3
    enough = [{"samples": [4500] * 10}] * 3
    state, outcome = metrics.detect(low, 100, 3000, {"end": 90, "since": 50})
    assert state["since"] is outcome is None
    state, outcome = metrics.detect(enough, 120, 3000, {"end": 100, "since": 50})
    assert state["since"] == 120 and outcome is None


def test_insufficient_samples_keep_rejection_and_timeout_safety_signal_separate():
    windows = [{"samples": [4500] * 2, "rejections": 1, "timeouts": 0},
               {"samples": [], "rejections": 0, "timeouts": 1},
               {"samples": [], "rejections": 0, "timeouts": 0}]
    state, detection = metrics.detect(windows, 100, 3000, {})
    assert detection is not None
    assert detection.sample_status == "insufficient_sample"
    assert detection.p95_ms is None and detection.threshold_exceeded_for_s == 0
    assert state["active"] is False and state["safety_active"] is True
    state, again = metrics.detect(windows, 110, 3000, state)
    assert again is None  # latch repeated safety windows
    state, _ = metrics.detect([{"samples": []}] * 3, 120, 3000, state)
    assert state["safety_active"] is False


def test_middleware_uses_shared_collector_without_waiting_for_storage(monkeypatch):
    class Sink:
        def __init__(self):
            self.events = []

        def emit(self, observation, kind, fields):
            self.events.append((observation.id, kind, fields))

    sink = Sink()
    monkeypatch.setattr(metrics, "_collector", sink)
    monkeypatch.setenv("ROUTE_PROVIDER", "real")

    async def app(scope, receive, send):
        metrics.outcome({"route_status": "ready", "completed_valid_route": True})
        await send({"type": "http.response.start", "status": 200, "headers": []})

    async def run():
        async def send(message):
            assert message["status"] == 200

        middleware = metrics.RouteMetricsMiddleware(app)
        await middleware({"type": "http", "method": "POST", "path": "/api/v1/routes/return", "headers": []},
                         None, send)

    asyncio.run(run())
    assert [kind for _, kind, _ in sink.events] == ["offer", "result", "response"]
    assert len({request_id for request_id, _, _ in sink.events}) == 1
    assert metrics.current_observation() is None



def test_observed_idle_window_has_zero_counts_but_no_latency_or_queue_observation():
    result = metrics.aggregate(100, {"observed": True}, [])
    assert result.metric.offered_requests == result.metric.backend_execution_count == 0
    assert result.metric.p95_ms is result.metric.queue_depth_max is None
    assert result.samples == []


def test_shared_request_keeps_its_share_observation_if_fallback_runs():
    rows = event_rows(100, 1, [800])
    rows["r0:shared:1"] = {}
    assert metrics.aggregate(100, rows, []).metric.shared_request_count == 1
