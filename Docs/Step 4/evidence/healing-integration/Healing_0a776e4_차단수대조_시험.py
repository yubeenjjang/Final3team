"""Diagnostic control: distinguish a known zero R2 shed count from missing data."""
import pytest
from api.healing.r2_execution import R2RecoveryCoordinator
from tests.healing.test_w49_w50_step2_execution import (
    ephemeral_postgres_urls, ephemeral_redis_url, isolated_healing_db,
    test_pg_redis_r2_rollback_before_validation_on_worse_or_timeout_and_close_unresolved as run_original,
)

def test_known_zero_r2_shed_allows_general_rejection_rollback(
    isolated_healing_db, ephemeral_redis_url, monkeypatch,
):
    async def known_zero(self, rows):
        return {int(row.window_at.timestamp()): 0 for row in rows}
    monkeypatch.setattr(R2RecoveryCoordinator, '_load_r2_shed_counts', known_zero)
    run_original(isolated_healing_db, ephemeral_redis_url, 'worse_rejection')