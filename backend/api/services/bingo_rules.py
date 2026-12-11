"""축제 빙고 규칙: 공통 미션, 판 만들기, 줄 판정, 카드 문구. DB를 모르는 순수 함수만 둔다.
"""
import random
from dataclasses import dataclass

CENTER = 4
CENTER_CELL = {"kind": "자동", "label": "축제 도착"}
LINES: tuple[tuple[int, int, int], ...] = (
    (0, 1, 2), (3, 4, 5), (6, 7, 8),
    (0, 3, 6), (1, 4, 7), (2, 5, 8),
    (0, 4, 8), (2, 4, 6),
)
MAX_PER_KIND = 3
NOTICES_PER_MINUTE = 6


@dataclass(frozen=True)
class Mission:
    kind: str
    label: str
    together: bool = False      # 동행 판에서만
    competitive: bool = False   # 혼잡할 때 뺀다


# 위험·통제 구역, 무대 앞자리 경쟁, 줄 새치기를 부추기는 문구는 넣지 않는다.
MISSIONS: tuple[Mission, ...] = (
    Mission("먹거리", "대표 먹거리 먹기"),
    Mission("먹거리", "처음 먹어 보는 간식 도전"),
    Mission("먹거리", "따뜻한 음료 한 잔"),
    Mission("공연", "메인 무대 공연 보기"),
    Mission("공연", "거리 공연 한 곡 끝까지 듣기"),
    Mission("포토", "포토존에서 사진"),
    Mission("포토", "축제 간판과 셀카"),
    Mission("체험", "체험 프로그램 참여"),
    Mission("체험", "만들기 부스 해 보기"),
    Mission("탐험", "처음 보는 부스 가 보기"),
    Mission("탐험", "야경 명소 찾기"),
    Mission("탐험", "인기 부스 먼저 찾기", competitive=True),
    Mission("구경", "기념품 거리 둘러보기"),
    Mission("구경", "축제 안내 지도 찾기"),
    Mission("함께", "동행 단체 사진", together=True),
    Mission("함께", "동행과 같은 메뉴 나눠 먹기", together=True),
)


def pick_cells(rng: random.Random, *, solo: bool, crowded: bool) -> list[dict[str, str]]:
    """가운데(4번)는 '축제 도착', 나머지 8칸은 같은 종류가 3칸을 넘지 않게 뽑는다."""
    pool = [m for m in MISSIONS if not (solo and m.together) and not (crowded and m.competitive)]
    rng.shuffle(pool)
    chosen: list[Mission] = []
    per_kind: dict[str, int] = {}
    for mission in pool:
        if per_kind.get(mission.kind, 0) < MAX_PER_KIND:
            chosen.append(mission)
            per_kind[mission.kind] = per_kind.get(mission.kind, 0) + 1
        if len(chosen) == 8:
            break
    if len(chosen) < 8:
        raise ValueError("공통 미션이 8개보다 적습니다")
    cells = [{"kind": m.kind, "label": m.label} for m in chosen]
    cells.insert(CENTER, dict(CENTER_CELL))
    return cells


def completed_lines(marked: set[int]) -> int:
    return sum(1 for line in LINES if all(cell in marked for cell in line))


def card_phrase(lines: int, done: int) -> str:
    """오늘의 축제 카드 한 줄 문구(MVP 고정 문구). AI 문구는 확장 단계."""
    if done >= 9:
        return "빈칸 하나 없이 꽉 채운 하루."
    if lines >= 3:
        return "가는 곳마다 줄이 그어진 날."
    if lines >= 1:
        return "한 줄을 완성할 만큼 부지런히 즐긴 날."
    if done >= 4:
        return "천천히, 하나씩 채워 간 축제."
    return "도착한 것만으로도 충분한 하루."


def mark_notice(name: str, label: str) -> str:
    return f"{name}님이 '{label}' 칸을 채웠어요"


def line_notice(lines: int) -> str:
    return f"{lines}줄 빙고 완성!"
