import asyncio
from types import SimpleNamespace
import pytest
from sqlalchemy import text
from api.jobs.healing_worker import AutoHealingWorker, W48HealingServiceFacade
from tests.healing.test_w49_w50_step2_execution import (
    ephemeral_postgres_urls, ephemeral_redis_url, isolated_healing_db,
)
from tests.healing.test_w49_w50_step3_worker import _create_live_overload_incident

@pytest.mark.parametrize('case,reason', [
    ('invalid', 'insufficient_sample'),
    ('normal_internal', 'insufficient_diagnosis'),
    ('denied', 'policy_rejected'),
])
def test_defer_is_committed_without_plan_and_cannot_reclaim_immediately(
    isolated_healing_db, monkeypatch, case, reason,
):
    engine, _ = isolated_healing_db
    iid, _ = _create_live_overload_incident(minutes_ago=101 + 20 * ["invalid", "normal_internal", "denied"].index(case))
    svc = W48HealingServiceFacade()
    original = svc.build_diagnosis_input
    def observation(incident):
        data = original(incident)
        if case == 'invalid':
            return None
        data['internal_p95_ms'] = 38 if case == 'normal_internal' else 4100
        return data
    monkeypatch.setattr(svc, 'build_diagnosis_input', observation)
    if case == 'denied':
        original_policy = svc.allowed_actions
        def policy(incident):
            data = original_policy(incident).model_dump(mode='json')
            data['allowed'] = []
            return SimpleNamespace(model_dump=lambda **kwargs: data)
        monkeypatch.setattr(svc, 'allowed_actions', policy)
    worker = AutoHealingWorker(
        worker_id='dayoung-defer-review', redis=None, service=svc,
        diagnosis_judge=lambda _: pytest.fail('B1 must not call Diagnosis'),
        recovery_judge=lambda _: pytest.fail('B1 must not call Recovery'),
        decision_mode='b1',
    )
    receipt = asyncio.run(worker.process_one_incident())
    assert receipt.incident_id == iid
    assert receipt.detail == reason
    with engine.connect() as db:
        claim = db.execute(text('SELECT released_at, release_reason, retry_not_before '
                                'FROM public.incident_agent_claims WHERE incident_id=:iid'),
                           {'iid': iid}).mappings().one()
        assert claim['released_at'] is not None
        assert claim['release_reason'] == 'b1_deferred:' + reason
        assert (claim['retry_not_before'] - claim['released_at']).total_seconds() == 300
        for table in ('agent_runs','incident_diagnostics','recovery_plans',
                      'recovery_reservations','recovery_attempts'):
            assert db.scalar(text(f'SELECT count(*) FROM public.{table} WHERE incident_id=:iid'),
                             {'iid': iid}) == 0
    assert svc.claim_incident_for_agent('dayoung-retry-review') is None