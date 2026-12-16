"""축제 빙고 A-11: 혼잡하면 경쟁형 미션을 뺀다. 외부 혼잡 API는 부르지 않는다."""
import asyncio
from datetime import datetime, timedelta, timezone

import pytest

from api.providers.seoul_citydata import PopulationReading
from api.routers.festivals import onsite
from api.schemas.festival_info import CrowdResponse, Coverage
from api.services import bingo_rules, mock_festival_info, seoul_crowd
from api.services.seoul_areas import SeoulArea
from api.services.seoul_crowd import SeoulCrowdService

from .test_my_account import register_and_login

NOW = datetime(2026, 12, 20, 15, 0, tzinfo=timezone(timedelta(hours=9)))
AREA = SeoulArea("TEST", "시험 구역", [[[(37.56, 126.97), (37.56, 126.99),
                                          (37.58, 126.99), (37.58, 126.97), (37.56, 126.97)]]])
ONGOING = "fst_000001"


class CountingProvider:
    def __init__(self) -> None:
        self.calls = 0

    async def fetch(self, area_code, quota):
        self.calls += 1
        return PopulationReading("붐빔", "red", "test", 1, 2, NOW, False)


# ---------------------------------------------------------------- seoul_crowd cache_only
def test_cache_only_without_cache_makes_no_call() -> None:
    provider = CountingProvider()
    service = SeoulCrowdService(provider, now=lambda: NOW, clock=lambda: 0.0)
    result = asyncio.run(service.get_area(AREA, cache_only=True))
    assert result.status == "unavailable" and result.data is None
    assert provider.calls == 0


def test_cache_only_uses_cached_reading_without_new_call() -> None:
    provider = CountingProvider()
    clock = [0.0]
    service = SeoulCrowdService(provider, now=lambda: NOW, clock=lambda: clock[0])
    asyncio.run(service.get_area(AREA))  # 평소 조회가 캐시를 채운다
    assert provider.calls == 1
    clock[0] = 600.0  # 60초 캐시는 지났지만 관측 45분 안
    result = asyncio.run(service.get_area(AREA, cache_only=True))
    assert result.data is not None and result.data.congest_level == "붐빔"
    assert provider.calls == 1


# ---------------------------------------------------------------- 혼잡 판정
def _mock_crowd(monkeypatch, level: str | None, status: str = "ok") -> None:
    async def fake(festival_id, scenario):
        response = CrowdResponse(festival_id=festival_id, status=status, source="seoul_citydata",
                                 coverage=Coverage(scope="seoul_only", region_code="SEOUL", supported=True))
        if level is not None:
            area = mock_festival_info._CROWD_AREAS[ONGOING]
            response.areas = [area.model_copy(update={"congest_level": level})]
        return response
    monkeypatch.setattr(onsite.seoul_crowd, "uses_real_crowd", lambda: False)
    monkeypatch.setattr(onsite.mock_festival_info, "get_crowd", fake)


@pytest.mark.parametrize(("level", "status", "expected"), [
    ("여유", "ok", False), ("보통", "ok", False),
    ("약간 붐빔", "ok", True), ("붐빔", "ok", True),
    (None, "ok", True),            # 값 없음(서울 밖·구역 없음)
    ("여유", "stale", True),       # 오래된 값은 모름
    (None, "unavailable", True),   # 조회 실패
])
def test_crowded_rule(monkeypatch, level, status, expected) -> None:
    _mock_crowd(monkeypatch, level, status)
    assert asyncio.run(onsite._crowded(ONGOING)) is expected


def test_crowded_real_mode_reads_cache_only(monkeypatch) -> None:
    seen = {}

    class Service:
        async def get_crowd(self, festival_id, **kwargs):
            seen.update(kwargs)
            raise RuntimeError("no cache")

    monkeypatch.setattr(seoul_crowd, "uses_real_crowd", lambda: True)
    monkeypatch.setattr(seoul_crowd, "get_service", lambda: Service())
    assert asyncio.run(onsite._crowded(ONGOING)) is True  # 오류면 모름 → 뺀다
    assert seen == {"cache_only": True}


# ---------------------------------------------------------------- A-11 API
@pytest.mark.parametrize(("level", "crowded"), [("붐빔", True), ("여유", False)])
def test_A11_create_passes_crowd_to_board(client, monkeypatch, level, crowded) -> None:
    _mock_crowd(monkeypatch, level)
    calls = []
    real_pick = bingo_rules.pick_cells

    def spy(rng, *, solo, crowded):
        calls.append(crowded)
        return real_pick(rng, solo=solo, crowded=crowded)

    monkeypatch.setattr(bingo_rules, "pick_cells", spy)
    headers = register_and_login(client, f"bingo_cr{int(crowded)}")[0]
    response = client.post(f"/api/v1/festivals/{ONGOING}/bingo", headers=headers)
    assert response.status_code == 201 and calls == [crowded]
    if crowded:
        competitive = {m.label for m in bingo_rules.MISSIONS if m.competitive}
        assert not competitive & {cell["label"] for cell in response.json()["cells"]}
