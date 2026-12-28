import asyncio
import json
import time
from datetime import datetime, timezone
from pathlib import Path
import pytest
from sqlalchemy import text
from api.jobs.healing_worker import AutoHealingWorker, W48HealingServiceFacade
from tests.healing.test_w49_w50_step2_execution import (
    ephemeral_postgres_urls, ephemeral_redis_url, isolated_healing_db,
)
from tests.healing.test_w49_w50_step3_worker import _create_live_overload_incident

def test_real_300_second_defer_retry(isolated_healing_db, monkeypatch):
    engine, _ = isolated_healing_db
    iid, _ = _create_live_overload_incident(minutes_ago=251)
    svc = W48HealingServiceFacade()
    monkeypatch.setattr(svc, 'build_diagnosis_input', lambda _: None)
    worker = AutoHealingWorker(worker_id='dayoung-wallclock-defer', redis=None,
        service=svc, decision_mode='b1',
        diagnosis_judge=lambda _: pytest.fail('unexpected model call'),
        recovery_judge=lambda _: pytest.fail('unexpected model call'))
    receipt = asyncio.run(worker.process_one_incident())
    assert receipt.incident_id == iid and receipt.status == 'insufficient_sample'
    with engine.connect() as db:
        initial = dict(db.execute(text('SELECT claim_token, released_at, release_reason, retry_not_before '
                                'FROM public.incident_agent_claims WHERE incident_id=:iid'),
                                {'iid':iid}).mappings().one())
    assert initial['release_reason'] == 'b1_deferred:insufficient_sample'
    assert (initial['retry_not_before']-initial['released_at']).total_seconds()==300
    assert svc.claim_incident_for_agent('dayoung-before-wait') is None
    start=time.monotonic()
    for step in range(1,7):
        time.sleep(50)
        print(json.dumps({'wait_seconds':round(time.monotonic()-start,3),'step':step}),flush=True)
    time.sleep(1)
    claim=svc.claim_incident_for_agent('dayoung-after-wait')
    assert claim is not None and claim['incident_id']==iid
    assert claim['claim_token']!=initial['claim_token']
    with engine.connect() as db:
        current = dict(db.execute(text('SELECT released_at, claim_token FROM public.incident_agent_claims '
                                       'WHERE incident_id=:iid'),{'iid':iid}).mappings().one())
        assert current['released_at'] is None
        for table in ('agent_runs','incident_diagnostics','recovery_plans','recovery_reservations','recovery_attempts'):
            assert db.scalar(text(f'SELECT count(*) FROM public.{table} WHERE incident_id=:iid'),{'iid':iid})==0
    elapsed=round(time.monotonic()-start,3)
    result={'code_commit':'0a776e44','mode':'real_wallclock_disposable_db_fixed_observation',
            'incident_id':iid,'release_reason':initial['release_reason'],
            'released_at':initial['released_at'].isoformat(),
            'retry_not_before':initial['retry_not_before'].isoformat(),
            'wait_elapsed_seconds':elapsed,'reclaimed_at_utc':datetime.now(timezone.utc).isoformat(),
            'reclaimed_same_incident':True,'new_claim_token':True,
            'agent_runs':0,'plans':0,'reservations':0,'applications':0,
            'live_model_calls':0,'clock_acceleration':False,'success':True}
    Path('wallclock-defer-result.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')