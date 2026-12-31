import json
from contextlib import nullcontext
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from agents import festival_agent
from api.schemas.assistant import AssistantRequest


FALLBACK = (
    "확인된 경로가 없어 이동 방법은 안내하지 못했어요. "
    "'서울역까지 가는 길 알려줘'처럼 목적지를 알려 주시면 길을 조회해 드릴게요."
)
REPORTED_ANSWER = (
    "1. 지하철: 해운대역에서 부산 지하철 2호선을 타고 사상역으로 이동합니다. "
    "사상역에서 1호선으로 환승 후 서울역까지 이동합니다. "
    "2. 버스: 해운대에서 서울행 고속버스를 이용할 수 있습니다. "
    "해운대 버스터미널에서 출발하여 서울 고속버스터미널이나 서울역으로 이동합니다."
)


@pytest.fixture
def run_answer(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "test-key")
    monkeypatch.setenv("ASSISTANT_ALLOW_MOCK_DATA", "true")
    monkeypatch.setattr(festival_agent.httpx2, "Client", lambda **_: nullcontext())
    completion = Mock()
    monkeypatch.setattr(festival_agent, "_completion", completion)
    execute = Mock()
    job = SimpleNamespace(query=AssistantRequest(
        request_id="assistant-route-answer", message="거기서 서울역까지는 어떻게 가?",
    ))

    def run(content, *, tool_calls=(), tool_results=()):
        completion.reset_mock()
        completion.side_effect = [*tool_calls, {"content": content}]
        execute.reset_mock()
        execute.side_effect = tool_results
        return festival_agent.run(
            job, lambda _: None,
            tool_executor_factory=lambda *_args, **_kwargs: SimpleNamespace(execute=execute),
        )

    return run, completion, execute


@pytest.mark.parametrize("content", [
    pytest.param(REPORTED_ANSWER, id="reported"),
    pytest.param("해운대역에서 2호선 타고 사상역까지 가.", id="informal"),
    pytest.param("KTX에 탑승 후 서울역까지 가시면 됩니다.", id="after-boarding"),
    pytest.param("시외버스를 이용해 고속터미널에 도착하세요.", id="take-bus"),
    pytest.param("사상역에서 1호선으로 갈아타 서울역에 도착합니다.", id="change-trains"),
    pytest.param("1호선으로 환승해 서울역까지 이동하시면 돼요.", id="transfer"),
    pytest.param("서울역에서 내려 광장으로 이동해.", id="alight-then-go"),
    pytest.param("다음으로 서울역에서 하차하세요.", id="alight-instruction"),
    pytest.param("2호선을 타세요.", id="board-instruction"),
    pytest.param("지하철로는 시청역까지 가시면 돼요.", id="go-by-subway"),
    pytest.param("서울역까지는 1호선을 타면 돼요.", id="destination-first"),
    pytest.param("사상역에서 내린 뒤 서울역으로 가세요.", id="after-alighting"),
    pytest.param("2호선을 타신 후 사상역까지 이동하세요.", id="polite-boarding"),
    pytest.param("1003번을 타시면 됩니다.", id="numbered-bus"),
    pytest.param("2호선을 타고\n사상역까지 가세요.", id="wrapped-sentence"),
    pytest.param("1. 2호선 탑승\n2. 사상역에서 환승\n3. 서울역 도착", id="numbered-steps"),
    pytest.param("**해운대역 → 사상역 → 서울역**", id="arrow-chain"),
    pytest.param("해운대역 (2호선) -> 사상역 (환승) -> 서울역", id="ascii-arrow"),
    pytest.param(
        "해운대역에서 2호선을 타고 서면역으로 이동하신 후, 1호선으로 환승하여 부산역까지 가실 수 있습니다. "
        "부산역에서 KTX를 이용하여 서울역으로 가실 수 있습니다.",
        id="reported-polite-answer",
    ),
    pytest.param("부산역에서 KTX를 이용하여 서울역으로 가실 수 있습니다.", id="polite-can-go"),
    pytest.param("김포공항에서 공항철도를 타고 서울역으로 이동하실 수 있어요.", id="polite-can-move"),
    pytest.param("KTX를 타고 부산역에 도착하실 수 있습니다.", id="polite-can-arrive"),
    pytest.param("지하철을 타고 부산역에 도착", id="arrive-at-station"),
    pytest.param("서울역에서 KTX를 타고 부산에 도착합니다", id="arrive-at-city"),
    pytest.param("해운대역에서 2호선을 타고 축제장에 도착하세요", id="arrive-at-festival"),
    pytest.param("사상역까지 지하철로 이동합니다", id="destination-before-mode"),
    pytest.param("사상역으로는 지하철로 이동합니다", id="station-direction-before-mode"),
    pytest.param("사상역에서 2호선으로 환승하실 수 있습니다.", id="polite-can-transfer"),
    pytest.param("그다음 수인분당선으로 환승하실 수 있어요.", id="named-line-transfer"),
    pytest.param("2호선을 타고 서면역으로 이동하신 후 개찰구를 나와 주세요.", id="after-polite-movement"),
    pytest.param("1호선을 타고 서울역으로 이동한 뒤 개찰구를 나와 주세요.", id="after-movement"),
    pytest.param("지하철을 타고 부산역으로 가신 뒤 KTX를 이용하시면 됩니다", id="after-polite-going-dwi"),
    pytest.param("지하철을 타고 부산역으로 가신 후 KTX를 이용하시면 됩니다", id="after-polite-going-hu"),
    pytest.param("지하철을 타고 부산역으로 간 뒤 KTX를 이용하시면 됩니다", id="after-going-dwi"),
    pytest.param("지하철을 타고 부산역으로 간 후 KTX를 이용하시면 됩니다", id="after-going-hu"),
    pytest.param("1호선을 타고 시청역까지 가십시오.", id="formal-imperative"),
    pytest.param("부산역에서 서울역까지 KTX를 이용하실 수 있습니다.", id="use-between-stations"),
    pytest.param("서울역까지는 부산역에서 KTX를 이용하실 수 있어요.", id="use-between-stations-destination-first"),
    pytest.param("시청역에서 1호선을 타고 …", id="board-a-specific-line"),
    pytest.param("M5107번 버스를 타세요.", id="letter-prefixed-bus-line"),
    pytest.param("1. 시청역 4번 출구에서 탑승하세요.\n2. 서울역에서 하차하세요.", id="pickup-and-alighting"),
    pytest.param("시청역 4번 출구에서 탑승하세요\n서울역에서 하차하세요", id="unpunctuated-alighting-step"),
    pytest.param("가" * 3960 + ". 1호선을 타고 서울역으로 이동하세요.", id="long-answer-tail"),
])
def test_replaces_entire_model_answer_with_unverified_route_steps(run_answer, content):
    run, completion, execute = run_answer

    assert run(content) == {"answer": FALLBACK, "used_tools": [], "is_mock": False}
    completion.assert_called_once()
    execute.assert_not_called()


@pytest.mark.parametrize("content", [
    pytest.param("환승 최소는 갈아타는 횟수가 가장 적은 경로예요.", id="fewer-transfers"),
    pytest.param("길찾기에서 환승 횟수와 도보 거리를 비교할 수 있어요.", id="compare-routes"),
    pytest.param("버스를 타고 서울역까지 가는 경로를 확인할 수 없어요.", id="lookup-failed"),
    pytest.param("목적지 이름을 알려 주시면 길을 조회해 드릴게요.", id="ask-destination"),
    pytest.param("가까운 역은 해운대역이에요.", id="nearest-station"),
    pytest.param("해운대역 3번 출구에서 도보 5분 거리예요.", id="walking-distance"),
    pytest.param("버스 정류장이 200m 안에 있어요.", id="nearby-stop"),
    pytest.param("주차가 어려우니 대중교통을 이용해 주세요.", id="transit-suggestion"),
    pytest.param("대중교통을 이용해 방문해 주세요.", id="generic-visit"),
    pytest.param("주차가 어려우니 대중교통으로 이동해 주세요.", id="generic-movement"),
    pytest.param("주말에는 주차가 어려우니 대중교통으로 이동해 주세요.", id="weekend-transit"),
    pytest.param("축제로 해운대역이 혼잡하니 버스로 이동해 주세요", id="festival-causes-crowd"),
    pytest.param("해운대역에 사람이 많으니 대중교통으로 이동하세요", id="crowd-at-station"),
    pytest.param("밤 10시까지 해운대역이 혼잡하니 버스로 이동하세요", id="crowd-until-clock-time"),
    pytest.param("밤 10시 30분까지 해운대역이 혼잡하니 버스로 이동하세요", id="crowd-until-clock-minute"),
    pytest.param("주말에는 해운대역이 혼잡하니 버스로 이동해 주세요", id="weekend-station-crowd"),
    pytest.param("해운대역 주변에 사람이 많으니 대중교통으로 이동하세요", id="crowd-near-station"),
    pytest.param("시청역 주변에 주차장이 부족하니 지하철로 이동해 주세요", id="parking-near-station"),
    pytest.param("오후에 비가 올 수 있으니 지하철로 이동하세요.", id="rain-transit"),
    pytest.param("대중교통을 이용해 축제장으로 이동하세요.", id="transit-to-festival"),
    pytest.param("버스정류장에서 버스를 타고 축제장에 도착하세요.", id="unnamed-stop"),
    pytest.param("지하철역에서 지하철을 타고 축제장까지 이동하세요.", id="unnamed-station"),
    pytest.param("부산지역에서 지하철을 타고 축제장으로 이동하세요.", id="region-is-not-a-station"),
    pytest.param("셔틀버스를 운행해요.", id="shuttle"),
    pytest.param("셔틀버스는 시청역 4번 출구에서 탑승하세요.", id="shuttle-pickup"),
    pytest.param("시청역 4번 출구에서 셔틀버스에 탑승하실 수 있습니다.", id="polite-shuttle-pickup"),
    pytest.param("1003번 버스는 시청역 4번 출구에서 탑승하세요.", id="numbered-bus-pickup"),
    pytest.param("부산역에서 KTX를 이용하실 수 있습니다.", id="use-at-one-station"),
    pytest.param("행사 때문에 1호선 시청역은 무정차 통과해요.", id="station-closure"),
    pytest.param("폭우로 해운대역에서 2호선을 탈 수 없어요.", id="service-suspended"),
    pytest.param("시청역으로 이동하는 셔틀버스가 운행 중이에요.", id="shuttle-destination"),
    pytest.param("버스에서 내릴 때 소지품을 확인하세요.", id="safety-reminder"),
    pytest.param("길찾기 → 환승 최소 설정을 선택해 주세요.", id="ui-arrow"),
    pytest.param("저녁에는 비가 올 수 있어요.", id="weather"),
    pytest.param("부산지역은 지금 비가 내려요.", id="rain-in-region"),
    pytest.param("서울 전역에 눈이 내려요.", id="snow-across-city"),
    pytest.param("서울역 앞에 눈이 내려요.", id="snow-at-station"),
    pytest.param("축제 개막식은 오후 6시에 시작해요.", id="schedule"),
    pytest.param("가족과 함께라면 빛 축제를 추천해요.", id="recommendation"),
    pytest.param("현재 서울역 주변은 다소 혼잡해요.", id="crowd"),
    pytest.param("해운대역에서 서울역까지 3시간이고 요금은 5만 원이에요.", id="time-and-fare"),
    pytest.param(
        "서울역까지 가는 경로를 찾지 못했어요. 지하철은 정상 운행 중이에요.",
        id="separate-sentences",
    ),
    pytest.param("서울역" * 1333 + ".", id="long-answer-without-steps"),
])
def test_keeps_model_answer_without_route_steps(run_answer, content):
    run, _, _ = run_answer

    assert run(content) == {"answer": content, "used_tools": [], "is_mock": False}


@pytest.mark.parametrize("is_mock", [False, True])
def test_filters_final_model_answer_after_tool_rounds(run_answer, is_mock):
    run, completion, execute = run_answer
    tool_names = ["search_festivals", "get_facilities", "get_facilities"]
    arguments = [{"q": "빛 축제"}, {"festival_id": "fst_light"}, {"festival_id": "fst_light"}]
    tool_calls = [
        {"tool_calls": [{
            "id": f"call_{index}", "type": "function",
            "function": {"name": name, "arguments": json.dumps(args, ensure_ascii=False)},
        }]}
        for index, (name, args) in enumerate(zip(tool_names, arguments, strict=True))
    ]

    result = run(
        REPORTED_ANSWER,
        tool_calls=tool_calls,
        tool_results=[
            {"ok": True, "data": {"items": [{"festival_id": "fst_light", "name": "빛 축제"}]}},
            {"ok": True, "data": {}, "is_mock": is_mock},
            {"ok": False, "error": {"code": "UNAVAILABLE"}},
        ],
    )

    expected = {
        "answer": FALLBACK,
        "used_tools": [
            {"tool": "search_festivals", "ok": True, "error_code": None},
            {"tool": "get_facilities", "ok": True, "error_code": None},
            {"tool": "get_facilities", "ok": False, "error_code": "UNAVAILABLE"},
        ],
        "is_mock": is_mock,
    }
    if not is_mock:
        expected["selected_festival_id"] = "fst_light"
    assert execute.call_count == 3
    assert completion.call_count == 4
    assert completion.call_args.kwargs["tools"] is False
    assert result == expected
