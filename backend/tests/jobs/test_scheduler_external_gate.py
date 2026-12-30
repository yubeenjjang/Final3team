"""로컬 기본 실행에서 스케줄러 외부 호출 작업 4종 차단 및 prod 기본 동작 유지 검증."""

from api.jobs import scheduler

EXTERNAL_JOBS = {
    "collect_festivals",
    "collect_festival_likes",
    "collect_seoul_culture",
}
INTERNAL_JOBS = {
    "purge_route_results",
    "maintain_companions",
    "retention",
    "prune_withdrawal_log",
    "classify_nol_types",
}


def test_external_jobs_disabled_by_default_in_local_unset_and_unknown(monkeypatch) -> None:
    monkeypatch.delenv("SCHEDULER_EXTERNAL_JOBS_ENABLED", raising=False)
    for app_env in ("local", "", "staging", "unknown"):
        if app_env:
            monkeypatch.setenv("APP_ENV", app_env)
        else:
            monkeypatch.delenv("APP_ENV", raising=False)
        assert scheduler.external_jobs_enabled() is False
        for job in scheduler.JOBS:
            if job.name in EXTERNAL_JOBS:
                assert job.enabled is not None and job.enabled() is False
            elif job.name in INTERNAL_JOBS:
                assert job.enabled is None


def test_external_jobs_enabled_by_default_in_prod(monkeypatch) -> None:
    monkeypatch.delenv("SCHEDULER_EXTERNAL_JOBS_ENABLED", raising=False)
    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("SEOUL_CULTURE_ENABLED", "false")
    assert scheduler.external_jobs_enabled() is True
    for job in scheduler.JOBS:
        if job.name == "collect_seoul_culture":
            assert job.enabled is not None and job.enabled() is False
        elif job.name in EXTERNAL_JOBS:
            assert job.enabled is not None and job.enabled() is True


def test_explicit_flag_overrides_app_env(monkeypatch) -> None:
    monkeypatch.setenv("APP_ENV", "local")
    monkeypatch.setenv("SCHEDULER_EXTERNAL_JOBS_ENABLED", "true")
    assert scheduler.external_jobs_enabled() is True

    monkeypatch.setenv("APP_ENV", "prod")
    monkeypatch.setenv("SCHEDULER_EXTERNAL_JOBS_ENABLED", "false")
    assert scheduler.external_jobs_enabled() is False
