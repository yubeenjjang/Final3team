"""맞춤 추천 5유형 점수표 v1.2 질문표 데이터.

계약 출처: 5유형_점수표_v1.1_초안.md 3절(유빈님 확인 2026-11-27).
v1.2(2026-12-01): 사람 체크 15개 결과로 반려견 배점·PG1 인정 근거 조정(PG1 0→40, P1 25→10, P2 25→10, P3 35→30, P4 15→10),
혼자 추천 기준 60→70(유빈님 12/1, 임시 — 검증 표본을 늘려 다시 판단).
"""

from dataclasses import dataclass

RULE_ID = "v1.2"
PASS_THRESHOLD = 60
LOW_COVERAGE_THRESHOLD = 40

FIVE_TYPES: tuple[str, ...] = (
    "family_relaxed",
    "friends_activity",
    "couple_photo",
    "pet",
    "solo",
)

TYPE_LABELS: dict[str, str] = {
    "family_relaxed": "가족 + 한가로움",
    "friends_activity": "친구 + 액티비티",
    "couple_photo": "연인 + 포토존",
    "pet": "반려견",
    "solo": "혼자",
}

# 유형별 추천 기준선. 혼자만 70점(유빈님 12/1 임시 결정), 나머지는 PASS_THRESHOLD.
TYPE_PASS_THRESHOLDS: dict[str, int] = {
    "family_relaxed": PASS_THRESHOLD,
    "friends_activity": PASS_THRESHOLD,
    "couple_photo": PASS_THRESHOLD,
    "pet": PASS_THRESHOLD,
    "solo": 70,
}


@dataclass(frozen=True)
class QuestionSpec:
    type_code: str
    qid: str
    text: str
    points: int
    required: bool = False
    exclude_on_yes: bool = False
    accepted_examples: tuple[str, ...] = ()
    rejected_examples: tuple[str, ...] = ()
    primary_fields: tuple[str, ...] = ()


QUESTIONS: tuple[QuestionSpec, ...] = (
    # 3-1 가족 + 한가로움 (family_relaxed) — 4개, 배점 합 100
    QuestionSpec(
        type_code="family_relaxed",
        qid="F1",
        text="어린이가 참여할 수 있다고 구체적으로 적혀 있나",
        points=30,
        required=True,
        accepted_examples=(
            'THEMECODE "어린이/청소년"·"가족"',
            'USE_TRGT "8세 이상"처럼 어린이가 포함되는 연령',
            "원문에 어린이 참여가 명시된 문장",
        ),
        rejected_examples=(
            '"누구나"',
            '"시민과 함께" 같은 일반 표현',
            "빈 agelimit",
        ),
        primary_fields=("USE_TRGT", "THEMECODE", "agelimit", "program", "overview"),
    ),
    QuestionSpec(
        type_code="family_relaxed",
        qid="F2",
        text="가족·보호자가 함께하는 프로그램이 있나",
        points=25,
        accepted_examples=("가족 단위·보호자 동반 참여라고 적힌 프로그램",),
        rejected_examples=("대상 표시 없는 일반 체험",),
        primary_fields=("program", "subevent", "overview"),
    ),
    QuestionSpec(
        type_code="family_relaxed",
        qid="F3",
        text="어린이용 놀이·체험·교육이 구체적으로 있나",
        points=30,
        accepted_examples=("어린이 대상이라고 적힌 놀이·체험·교육",),
        rejected_examples=("대상이 적혀 있지 않은 만들기 체험",),
        primary_fields=("program", "subevent"),
    ),
    QuestionSpec(
        type_code="family_relaxed",
        qid="F4",
        text="연령 제한 또는 이용 대상이 안내돼 있나",
        points=15,
        accepted_examples=("agelimit 값", 'USE_TRGT 값("누구나" 포함)'),
        rejected_examples=("빈 agelimit", "대상 언급 없음"),
        primary_fields=("agelimit", "USE_TRGT"),
    ),
    # 3-2 친구 + 액티비티 (friends_activity) — 6개, 배점 합 100
    QuestionSpec(
        type_code="friends_activity",
        qid="AG",
        text="나이 제한 없이 누구나 참여할 수 있는 대상인가",
        points=0,
        required=True,
        accepted_examples=(
            'USE_TRGT "누구나"',
            '원문의 "누구나"·"전 연령"·"남녀노소"·"시민 누구나"·"누구나 참여 가능"처럼 누구나라는 뜻이 담긴 표현',
            "성인이 포함된 대상",
            '"만 18세 이상"·"만 13세 이상"·"성인"처럼 성인이 포함되는 연령 조건 (나이 하한만 있음)',
        ),
        rejected_examples=("어린이 전용·가족 전용 프로그램만 있음 (→ no)", '"초등학생 대상"처럼 성인이 빠지는 대상 (→ no)'),
        primary_fields=("USE_TRGT", "agelimit", "program"),
    ),
    QuestionSpec(
        type_code="friends_activity",
        qid="A1",
        text="방문객이 직접 하는 체험(만들기·실습·게임·스포츠 등)이 있나",
        points=40,
        required=True,
        accepted_examples=('"직접 배워보는 원데이 클래스"처럼 방문객이 하는 활동',),
        rejected_examples=(
            "공연·시연 관람",
            '"다채로운 즐길 거리"',
            '내용 없이 "체험 프로그램 운영"만 있음',
        ),
        primary_fields=("program", "subevent", "overview"),
    ),
    QuestionSpec(
        type_code="friends_activity",
        qid="A2",
        text="협동·팀·경연·미션 중 하나가 있나",
        points=20,
        accepted_examples=("팀 대항, 경연 참가, 미션 수행이 적힌 활동",),
        rejected_examples=("같이 만든다는 말만 있고 공동 목표·경연이 없음",),
        primary_fields=("program", "subevent"),
    ),
    QuestionSpec(
        type_code="friends_activity",
        qid="A3",
        text="서로 다른 참여 체험이 2개 이상인가",
        points=20,
        accepted_examples=("춤 배우기 + 소품 만들기처럼 종류가 다른 체험 2개",),
        rejected_examples=("같은 체험을 다르게 부른 것", "먹거리·장터·관람"),
        primary_fields=("program", "subevent"),
    ),
    QuestionSpec(
        type_code="friends_activity",
        qid="A4",
        text="운영 시간이 안내돼 있나",
        points=10,
        accepted_examples=('playtime "11:00~20:30" 같은 값',),
        rejected_examples=("빈 값", '"저녁" 같은 모호한 말'),
        primary_fields=("playtime", "PRO_TIME"),
    ),
    QuestionSpec(
        type_code="friends_activity",
        qid="A5",
        text="참여 대상 또는 신청 방법이 안내돼 있나",
        points=10,
        accepted_examples=("USE_TRGT 값", "bookingplace 값", "신청 방법 문장"),
        rejected_examples=("빈 bookingplace와 대상 언급 없음",),
        primary_fields=("USE_TRGT", "agelimit", "bookingplace"),
    ),
    # 3-3 연인 + 포토존 (couple_photo) — 5개, 배점 합 100
    QuestionSpec(
        type_code="couple_photo",
        qid="C1",
        text="포토존 또는 촬영 배경이 되는 설치형 볼거리(조형물·빛 전시·정원·꽃)가 있나",
        points=40,
        required=True,
        accepted_examples=('"포토존"', "빛 조형물 전시", "꽃 정원", "대형 조형물"),
        rejected_examples=(
            "자료 전시(사진·문헌 아카이브)",
            "공연 무대",
            '"야경이 예쁘다"',
            "야간 운영·주변 카페만 있음",
        ),
        primary_fields=("overview", "program", "subevent"),
    ),
    QuestionSpec(
        type_code="couple_photo",
        qid="C2",
        text='"포토존·촬영 공간"이라는 공식 이름이 있나',
        points=20,
        accepted_examples=('원문에 "포토존", "포토 스팟", "촬영 공간"이라고 적힘',),
        rejected_examples=("볼거리는 있지만 그런 이름이 없음",),
        primary_fields=("overview", "program", "subevent"),
    ),
    QuestionSpec(
        type_code="couple_photo",
        qid="C3",
        text="조명·빛·미디어아트 프로그램이 있나",
        points=20,
        accepted_examples=("빛 전시", "미디어아트", "조명 연출"),
        rejected_examples=('"밤에 열린다"만 있음',),
        primary_fields=("overview", "program"),
    ),
    QuestionSpec(
        type_code="couple_photo",
        qid="C4",
        text="볼거리의 관람 가능 시간이 안내돼 있나",
        points=10,
        accepted_examples=("playtime 값", '"관람 시간은 매일 …" 문장'),
        rejected_examples=("빈 값",),
        primary_fields=("playtime", "overview"),
    ),
    QuestionSpec(
        type_code="couple_photo",
        qid="C5",
        text="두 사람이 함께하는 프로그램이 있나",
        points=10,
        accepted_examples=("2인 참여·커플 대상이라고 적힌 프로그램",),
        rejected_examples=("대상 표시 없는 일반 프로그램",),
        primary_fields=("program", "subevent"),
    ),
    # 3-4 반려견 (pet) — 5개, 배점 합 100
    QuestionSpec(
        type_code="pet",
        qid="PG1",
        text="반려견 동반 허용이 공식 근거로 명시돼 있나",
        points=40,
        required=True,
        accepted_examples=(
            "축제 공식 안내(관광공사·서울 문화행사 원문)에 동반 허용이 적힘",
            "반려동물 동반여행 API의 이 축제 항목에 동반 가능이 적힘",
            "축제 공식 안내에 반려견(반려동물)과 보호자가 함께 참여하는 축제·프로그램이라고 적힘",
        ),
        rejected_examples=(
            "주변 공원·카페·시설 규정",
            "행사장 장소의 일반 규정",
            '"반려인 환영" 같은 모호한 홍보',
            "다른 연도 안내",
            "반려동물 용품 판매·입양 홍보·반려식물·'펫' 글자만 있음",
        ),
        primary_fields=("overview", "program", "subevent", "pet_api"),
    ),
    QuestionSpec(
        type_code="pet",
        qid="P1",
        text="동반 허용 구역·제한 구역이 안내돼 있나",
        points=10,
        accepted_examples=("동반 가능 구역과 출입 제한 구역이 구체적으로 적힘",),
        rejected_examples=("구역 언급 없음",),
        primary_fields=("overview", "program", "subevent", "pet_api"),
    ),
    QuestionSpec(
        type_code="pet",
        qid="P2",
        text="목줄·이동장·크기 등 동반 조건이 안내돼 있나",
        points=10,
        accepted_examples=("목줄 필수, 이동장 필수, 크기 제한 등",),
        rejected_examples=("조건 언급 없음",),
        primary_fields=("overview", "program", "subevent", "pet_api"),
    ),
    QuestionSpec(
        type_code="pet",
        qid="P3",
        text="반려견과 함께하는 프로그램이 있나",
        points=30,
        accepted_examples=("반려견 동반 참여 프로그램이 적힘",),
        rejected_examples=("반려견 용품 판매 부스만 있음",),
        primary_fields=("overview", "program", "subevent", "pet_api"),
    ),
    QuestionSpec(
        type_code="pet",
        qid="P4",
        text="반려견 편의시설(급수·휴식 공간 등)이 안내돼 있나",
        points=10,
        accepted_examples=("급수대·휴식 공간·배변 시설",),
        rejected_examples=("일반 편의시설",),
        primary_fields=("overview", "program", "subevent", "pet_api"),
    ),
    # 3-5 혼자 (solo) — 7개, 배점 합 100
    QuestionSpec(
        type_code="solo",
        qid="SG1",
        text="개인 입장 근거(대상 누구나 · 무료 관람 · 개인 티켓 · 1인 신청 중 하나)가 있나",
        points=0,
        required=True,
        accepted_examples=(
            'USE_TRGT "누구나"',
            'usetimefestival "무료"',
            "개인 티켓",
            "1인 신청 가능",
        ),
        rejected_examples=('근거 없이 "혼자 가도 괜찮다"는 추측',),
        primary_fields=("USE_TRGT", "usetimefestival", "IS_FREE", "bookingplace"),
    ),
    QuestionSpec(
        type_code="solo",
        qid="SX1",
        text="2인 이상·팀 단위만 가능하다고 적혀 있나",
        points=0,
        required=False,
        exclude_on_yes=True,
        accepted_examples=('축제 전체 또는 추천 근거 프로그램 전부가 "2인 이상", "팀 단위 신청만"이라고 적힘 (→ yes면 제외)',),
        rejected_examples=("일부 프로그램만 팀 단위 (다른 1인 프로그램이 있으면 그 프로그램으로 계산)",),
        primary_fields=("program", "bookingplace", "overview"),
    ),
    QuestionSpec(
        type_code="solo",
        qid="S1",
        text="개인이 이용할 전시·공연·해설·체험이 구체적으로 있나",
        points=40,
        required=True,
        accepted_examples=("전시, 해설 공연, 상설 체험처럼 구체적인 프로그램",),
        rejected_examples=('"볼거리가 많다" 같은 홍보 문구',),
        primary_fields=("program", "overview"),
    ),
    QuestionSpec(
        type_code="solo",
        qid="S2",
        text="회차·팀 없이 운영 시간 중에 이용하는 상설 전시·체험이 있나",
        points=25,
        accepted_examples=('"상설체험이 운영된다"', '"관람 시간은 매일 …"인 전시'),
        rejected_examples=("정해진 회차 공연만 있음",),
        primary_fields=("program", "overview", "playtime"),
    ),
    QuestionSpec(
        type_code="solo",
        qid="S3",
        text="운영 시간이 안내돼 있나",
        points=10,
        accepted_examples=("playtime 값",),
        rejected_examples=("빈 값",),
        primary_fields=("playtime", "PRO_TIME"),
    ),
    QuestionSpec(
        type_code="solo",
        qid="S4",
        text="현장 입장 또는 개인 예약 방법이 안내돼 있나",
        points=10,
        accepted_examples=("bookingplace 값", '"현장 입장" 문장'),
        rejected_examples=("빈 bookingplace",),
        primary_fields=("bookingplace", "overview"),
    ),
    QuestionSpec(
        type_code="solo",
        qid="S5",
        text="감상(전시·공연 관람) 말고 즐길 프로그램이 2개 이상인가",
        points=15,
        accepted_examples=("원데이 클래스 + 만들기 체험 + 먹거리·장터처럼 관람이 아닌 서로 다른 프로그램 2개 이상",),
        rejected_examples=(
            "공연 2개처럼 관람만 여러 개",
            '내용 없이 "체험 및 이벤트 프로그램"만 있음',
            '"다채로운 즐길 거리"',
        ),
        primary_fields=("program", "subevent"),
    ),
)

QUESTION_BY_ID: dict[str, QuestionSpec] = {q.qid: q for q in QUESTIONS}
QUESTIONS_BY_TYPE: dict[str, tuple[QuestionSpec, ...]] = {
    type_code: tuple(q for q in QUESTIONS if q.type_code == type_code)
    for type_code in FIVE_TYPES
}
