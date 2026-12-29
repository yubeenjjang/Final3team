"""Regression tests for UTIC non-retryable cooldown and admin API integration status."""

import asyncio
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from api.providers import traffic_incidents as ti
from api.services import api_call_status, api_integration_status


class _FakeUticClient:
    def __init__(self, responses: list[object]) -> None:
        self._responses = list(responses)
        self.calls = 0
        self.now_dt = datetime(2026, 12, 29, 12, 0, tzinfo=timezone.utc)

    def now(self) -> datetime:
        return self.now_dt

    async def request(self, *args, **kwargs):
        self.calls += 1
        await asyncio.sleep(0)
        item = self._responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.mark.asyncio
async def test_utic_non_retryable_cooldown_single_flight_and_recovery(monkeypatch):
    recorded: list[tuple[str, str, dict]] = []

    async def fake_record(provider, status, **kwargs):
        recorded.append((provider, status, kwargs))

    monkeypatch.setattr(ti, "record_result", fake_record)

    class _DummyStore:
        def __init__(self) -> None:
            self.saved = None

        async def save(self, reading) -> None:
            self.saved = reading

    err = ti._UticNonRetryableError(error_code="ip_not_allowed", error_summary="허용 IP 미등록")
    client = _FakeUticClient([err, []])
    store = _DummyStore()
    state = ti.UticRefreshState(cooldown_s=600.0)
    now_m = [1000.0]

    # Concurrent calls on first failure: single-flight ensures only 1 external call
    r1, r2 = await asyncio.gather(
        ti.refresh_utic_once(client, store, state, now_monotonic=lambda: now_m[0]),
        ti.refresh_utic_once(client, store, state, now_monotonic=lambda: now_m[0]),
    )
    assert (r1, r2) == (True, False)
    assert client.calls == 1
    assert len(recorded) == 1
    assert recorded[0][1] == "failed"
    assert recorded[0][2]["error_code"] == "ip_not_allowed"
    assert recorded[0][2]["error_summary"] == "허용 IP 미등록"
    assert recorded[0][2]["cooldown_until"] is not None

    # During 600s cooldown: no external call and no status/last_checked_at overwrite
    now_m[0] = 1599.0
    ran = await ti.refresh_utic_once(client, store, state, now_monotonic=lambda: now_m[0])
    assert ran is False
    assert client.calls == 1
    assert len(recorded) == 1

    # After 600s TTL expiry: retries and recovers
    now_m[0] = 1600.0
    client.now_dt = datetime(2026, 12, 29, 12, 10, tzinfo=timezone.utc)
    ran = await ti.refresh_utic_once(client, store, state, now_monotonic=lambda: now_m[0])
    assert ran is True
    assert client.calls == 2
    assert len(recorded) == 2
    assert recorded[1][1] == "success"
    assert state.cooldown_until is None


def test_admin_integration_status_distinguishes_states_and_keeps_compat(monkeypatch, tmp_path: Path):
    quota_file = tmp_path / "route_quota.json"
    kst_today = datetime.now(timezone(timedelta(hours=9))).date().isoformat()
    quota_file.write_text(json.dumps({"date": kst_today, "counts": {"tmap": 5}}), encoding="utf-8")

    monkeypatch.setenv("ROUTE_PROVIDER", "real")
    monkeypatch.setenv("TMAP_APP_KEY", "dummy-tmap")
    monkeypatch.setenv("ROUTE_TMAP_DAILY_LIMIT", "1")
    monkeypatch.setenv("ROUTE_QUOTA_FILE", str(quota_file))
    monkeypatch.setenv("UTIC_ENABLED", "true")
    monkeypatch.setenv("UTIC_API_KEY", "dummy-utic")
    monkeypatch.setenv("METRO_ELEVATOR_LIVE", "false")
    monkeypatch.setenv("SEOUL_OPEN_API_KEY", "dummy-seoul")
    monkeypatch.setenv("SEOUL_CULTURE_ENABLED", "false")
    monkeypatch.setenv("VISIT_FORECAST_PROVIDER", "real")
    monkeypatch.setenv("DATA_GO_KR_SERVICE_KEY", "dummy-public")

    now_utc = datetime.now(timezone.utc)
    monkeypatch.setattr(
        api_call_status,
        "read_detailed_results",
        lambda: {
            "tmap": {
                "status": "success",
                "checked_at": now_utc - timedelta(hours=2),
                "last_success_at": now_utc - timedelta(hours=2),
                "error_code": None,
                "error_summary": None,
                "cooldown_until": None,
            },
            "utic": {
                "status": "failed",
                "checked_at": now_utc - timedelta(minutes=1),
                "last_success_at": None,
                "error_code": "ip_not_allowed",
                "error_summary": "허용 IP 미등록",
                "cooldown_until": now_utc + timedelta(minutes=9),
            },
        },
    )

    class _DummyDb:
        def execute(self, *args, **kwargs):
            class _Res:
                def all(self):
                    return []
            return _Res()

        def __enter__(self):
            return self

        def __exit__(self, *args):
            return False

    monkeypatch.setattr(api_integration_status, "service_db_session", lambda: _DummyDb())

    items = {item.id: item for item in api_integration_status.list_integrations()}

    # Quota exhausted + last_success_at preserved
    assert items["tmap"].mode == "live"
    assert items["tmap"].observation == "success"
    assert items["tmap"].call_availability == "quota_exhausted"
    assert items["tmap"].last_success_at is not None

    # Cooldown + sanitized failure reason
    assert items["utic"].mode == "live"
    assert items["utic"].observation == "failed"
    assert items["utic"].call_availability == "cooldown"
    assert items["utic"].error_code == "ip_not_allowed"
    assert items["utic"].error_summary == "허용 IP 미등록"

    # Disabled by config vs excluded from scope
    assert items["seoul_elevator"].config_state == "disabled_by_config"
    assert items["seoul_elevator"].call_availability == "disabled"
    assert items["seoul_culture"].config_state == "excluded_from_scope"
    assert items["visit_forecast"].config_state == "excluded_from_scope"
