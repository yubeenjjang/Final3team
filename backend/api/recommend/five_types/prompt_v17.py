"""기준표 v1.7과 DB 원문으로 12/14 시험 프롬프트를 조립한다."""

from pathlib import Path

from api.recommend.five_types.sources import FestivalSourceBundle

PROMPT_VERSION = "five-types-v1.7"
RULE_ID = "v1.7"
_CRITERIA = Path(__file__).with_name("criteria_v1_7.md").read_text(encoding="utf-8").strip()

INTRO = """당신은 축제 소개글을 읽고 누구와 가기 좋은 축제인지 판단합니다.
아래 기준표와 축제 공식 원문만 사용하세요.
"""
TASK = """[할 일]
다섯 유형을 각각 판단한 뒤, 공통 규칙 4로 최종 추천을 결정한다.
- '판단'의 유형 값은 네 단계(충분, 일부, 거의 없음, 알 수 없음) 중 하나다. '인용'은 원문에 연속해서 있는 구절 하나를 그대로 적는다. 해당 구절이 없으면 빈 문자열을 적는다.
- '추천'에는 공통 규칙 4를 통과한 유형만 넣는다. '프로그램'은 추천 근거인 구체적인 공식 프로그램·공간 또는 경험 이름이다. '활동인용'은 그 프로그램이 실제로 무엇인지 보여 주는 원문 구절, '중심인용'은 그 프로그램이 왜 핵심인지(가족의 어린이 대상 공간·프로그램이면 대상이 어린이라는 것) 보여 주는 제목·소개·프로그램 목록의 원문 구절이다. 둘 다 원문에 연속해서 있는 구절을 글자 그대로 적는다. 인용 두 곳을 이어붙이지 않는다.
- 같은 프로그램을 여러 유형의 근거로 쓰면, 유형마다 '이유'에 그 동행이 얻는 서로 다른 경험과 충족한 기준(F1~F5, S1~S4 등)을 적는다.
- '보류'에는 '충분'이지만 공통 규칙 4의 ①·② 확인에서 빠진 유형마다 이유를 한 줄로 설명한다. 다른 유형과 근거가 겹친다는 이유로 보류하지 않는다.
- 추천과 보류에 같은 유형이 중복되지 않게 한다. 해당 항목이 없으면 빈 배열을 쓴다. 파일을 읽거나 도구를 쓰지 말고 아래 형식의 JSON 하나만 답한다.
{
  "판단":{
    "가족":{"단계":"","인용":"","이유":""},
    "친구":{"단계":"","인용":"","이유":""},
    "연인":{"단계":"","인용":"","이유":""},
    "반려견":{"단계":"","인용":"","이유":""},
    "혼자":{"단계":"","인용":"","이유":""}
  },
  "추천":[{"유형":"","프로그램":"","활동인용":"","중심인용":"","이유":""}],
  "보류":[{"유형":"","이유":""}]
}
"""


def render_source(bundle: FestivalSourceBundle) -> str:
    lines = [f"축제명: {bundle.title}"]
    if bundle.start_date or bundle.end_date:
        lines.append(f"기간: {bundle.start_date or '?'} ~ {bundle.end_date or '?'}")
    for item in bundle.items:
        lines.extend(("", f"[{item.source_id}/{item.field}]", item.text))
    return "\n".join(lines) + "\n\n"


def build_prompt(bundle: FestivalSourceBundle) -> str:
    return f"{INTRO}\n[기준표]\n{_CRITERIA}\n\n[축제 원문]\n{render_source(bundle)}{TASK}"
