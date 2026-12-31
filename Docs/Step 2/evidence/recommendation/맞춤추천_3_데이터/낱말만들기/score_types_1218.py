"""저장된 판정과 축제 원문으로 5유형 점수기를 시험한다."""
import argparse
import json
import re
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from datetime import date
from math import sqrt
from pathlib import Path

ROOT = Path(__file__).resolve().parent
FAMILY = ROOT.parent / "family-test-1218"
REFERENCE_DATE = "2026-12-18"
RANK_DATE = date.fromisoformat(REFERENCE_DATE)
ITEMS = {
    "가족": ("G1", "G2", "G3"),
    "반려견": ("P0", "P1", "P2", "P3"),
    "혼자": ("S1", "S2", "S6", "S5"),
    "연인": ("R1", "R2", "R3", "R4"),
    "친구": ("F1", "F2"),
}
NAMES = {
    "G1": "아이 놀이", "G2": "아이 체험", "G3": "배움·교육",
    "P0": "동반 허용", "P1": "허용 조건", "P2": "반려견이 머물고 놀 곳", "P3": "보호자도 즐길 거리",
    "S1": "문화예술 관람", "S2": "스포츠·레포츠 참가", "S6": "교육·체험 참여", "S5": "먹거리 중심",
    "R1": "걸으며 경관 감상", "R2": "공연·전시·축제 관람", "R3": "즐길 거리", "R4": "먹고 마시기",
    "F1": "몸으로 함께 하는 활동", "F2": "함께 보는 대중 공연",
}
MULTIPLIERS = {
    "G1": 19.3 / 9.3, "G2": 5.5 / 2.7, "G3": 5.1 / 2.0,
    "P2": 1.0,
    "S1": 1.39, "S2": 1.53, "S6": 2.27,
    "R1": 1.0, "R2": 2.07, "R3": 1.52, "R4": 1.11,
    "F1": 1.34, "F2": 1.2,
}
SPECIAL_ANSWERS = {
    "P0": ("답", "허용", "없음"), "P1": ("조건", None, []),
    "P3": ("답", "있음", "없음"), "S5": ("답", "예", "아니오"),
}
STAGES = ("없음", "일부", "중심")
JOSA = re.compile(r"(에서는|에서|으로|에는|을|를|의|와|과)$")
STOP = {
    "프로그램", "다양한", "있는", "함께", "운영", "직접", "각종", "참여", "참여하는", "즐기는",
    "즐길", "있다", "통해", "위한", "등", "및", "개의", "함께하는", "가능", "진행", "대상", "행사", "축제",
}
# The same patterns are used to extract and measure permission phrases. Each match
# includes a dog/pet designation and a concrete permission, activity or place.
PET = r"(?:반려견|반려동물|애완견|애완동물)"
ALLOW_PHRASES = {
    "반려견·반려동물 동반 허용":
        re.compile(PET + r"(?:의)?\s*동반(?:이|은|도)?\s*(?:가능|허용|참여)"),
    "반려견·반려동물과 함께 걷기·참가":
        re.compile(PET + r"과\s+(?:보호자가[^.!?\n]{0,12})?함께\s*"
                   r"(?:걷[고는기]|참여|참가|멍때리기\s*대회|책을\s*읽[고는기])"),
    "반려견·반려동물 전용 공간":
        re.compile(PET + r"\s*(?:(?:전용|이동식)\s*)?(?:놀이터|포토존|수영장|운동장)"),
}
PET_RESTRICT = re.compile(
    PET + r"(?:의|은|는|이|을)?\s*(?:동반\s*)?(?:출입|입장|동반)(?:은|는|이|을|을\s*할\s*수)?\s*"
    r"(?:제한|금지|불가|안\s*됩|할\s*수\s*없)"
)
TITLE_KID = re.compile(r"(어린이|키즈|유아|아동|가족)")
KID = r"(어린이|유아|아동|키즈|초등학생|초등|미취학|영유아)"
KID_TARGET = re.compile(KID + r"[^.\n]{0,8}?(대상|전용|체험|놀이|참여|프로그램|교실|과학관)|대상\s*[:：]?\s*[^.\n]{0,4}" + KID)
KID_FEE = re.compile(KID + r"[^.\n]{0,6}(무료|요금|할인|\d+\s*원|입장료)")
CHILD_ONLY = re.compile(
    r"(?m)^\s*[-※]?\s*(?:전체\s*)?(?:참여|참가)\s*대상\s*[:：]\s*"
    + KID + r"(?:\s*(?:및|와|과|·)\s*(?:보호자|학부모))?(?:\s*(?:만|한정))?\s*$"
)
GROUP_ONLY = re.compile(
    r"(?m)^\s*[-※]?\s*(?:전체\s*)?(?:참여|참가)\s*(?:대상|단위|조건)\s*[:：]\s*"
    r"(?:[2두]\s*(?:인|명)\s*(?:이상|1\s*조)|가족\s*단위)\s*(?:만|한정|필수)\s*$"
)
PROGRAM_HEADING = re.compile(r"(?m)^\s*(?:\d+[.)]\s*|\[[^\]\n]+\]\s*)")
PAIRS = (("중심", "일부"), ("일부", "없음"), ("중심", "없음"))


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def normalize(text):
    return " ".join(text.split())


def words(text):
    return {
        word for raw in re.findall(r"[가-힣A-Za-z]+", text)
        if len(word := JOSA.sub("", raw)) >= 2 and word not in STOP
    }


def is_positive(code, data):
    if code == "P1":
        return bool(data["조건"])
    if code in SPECIAL_ANSWERS:
        key, positive, _ = SPECIAL_ANSWERS[code]
        return data[key] == positive
    return data["단계"] in ("중심", "일부")


@dataclass
class Festival:
    id: str
    title: str
    start: str
    end: str
    fields: dict[str, str]
    first: str
    body: str
    raw_length: int

    @classmethod
    def from_raw(cls, raw):
        sections = defaultdict(list)
        for entry in raw["texts"]:
            sections[entry["field"]].append(entry["text"])
        fields = {key: "\n".join(parts) for key, parts in sections.items()}
        overview = fields.get("overview", "").strip()
        sentences = list(re.finditer(r"(?<=[.!?다])\s+", overview))
        split_at = sentences[1].start() if len(sentences) >= 2 else len(overview)
        first = overview[:split_at]
        body = "\n".join([overview[split_at:].lstrip(), *(v for k, v in fields.items() if k != "overview")])
        length = len(raw["title"]) + sum(len(t["text"]) for t in raw["texts"])
        return cls(raw["festival_id"], raw["title"], raw["start_date"], raw["end_date"],
                   fields, normalize(first), normalize(body), length)

    @property
    def text(self):
        return "\n".join([normalize(self.title), *(normalize(v) for v in self.fields.values())])

    @property
    def in_season(self):
        return bool(self.end and self.end >= REFERENCE_DATE)

    @property
    def ongoing(self):
        return bool(self.start and self.in_season and self.start <= REFERENCE_DATE)


@dataclass
class Audit:
    sizes: dict[str, int] = field(default_factory=dict)
    checked: Counter = field(default_factory=Counter)
    invalid: Counter = field(default_factory=Counter)
    missing: Counter = field(default_factory=Counter)
    lowered: Counter = field(default_factory=Counter)
    failures: list = field(default_factory=list)


def audit_item(audit, batch, festival, code, data):
    sources = [normalize(s) for s in (festival.title, festival.start, festival.end, *festival.fields.values()) if s]
    rejected = False
    for key in ("인용", "중심인용"):
        values = data.get(key, "")
        if isinstance(values, str):
            values = [values]
        for value in map(normalize, values):
            if not value:
                continue
            audit.checked[key] += 1
            if not any(value in source for source in sources):
                audit.invalid[key] += 1
                audit.failures.append((batch, festival.id, code, key, value, "불일치"))
                rejected = True

    # A required but empty piece of evidence also cannot support a positive decision.
    if code == "여러개":
        required = ("인용",) if data["답"] else ()
    elif code == "P0":
        required = ("인용",) if data["답"] != "없음" else ()
    elif data.get("단계") == "중심":
        required = ("인용", "중심인용")
    else:
        required = ("인용",) if is_positive(code, data) else ()
    for key in required:
        value = data.get(key, "")
        if not any(normalize(s) for s in ([value] if isinstance(value, str) else value)):
            audit.missing[key] += 1
            audit.failures.append((batch, festival.id, code, key, "", "필수 인용 누락"))
            rejected = True

    if rejected:
        audit.lowered[code] += 1
        clean = {**data, "인용": [] if code == "여러개" else ""}
        if "중심인용" in data:
            clean["중심인용"] = ""
        if code == "여러개":
            clean["답"] = False
        elif code in SPECIAL_ANSWERS:
            key, _, negative = SPECIAL_ANSWERS[code]
            clean[key] = negative
        else:
            clean["단계"] = "없음"
        return clean
    return data


def load_judgments(folder, prefix, types, festivals, allowed_ids):
    audit = Audit()
    judgments = {}
    for index in range(1, 31):
        name = f"{prefix}{index:02}"
        path = folder / f"{name}.json"
        if not path.is_file():
            continue
        batch = read_json(path)["results"]
        audit.sizes[name] = len(batch)
        for row in batch:
            key = row["festival_id"]
            if key not in allowed_ids or key in judgments:
                raise ValueError(f"{path}: unexpected or duplicate festival {key}")
            judgments[key] = {}
            for kind in types:
                items = row if kind == "가족" else row[kind]
                codes = (*ITEMS[kind], "여러개") if kind == "가족" else ITEMS[kind]
                judgments[key][kind] = {
                    code: audit_item(audit, name, festivals[key], code, items[code]) for code in codes
                }
    return judgments, audit


@dataclass
class Candidate:
    term: str
    quotes: int
    train_count: int
    judged_count: int
    hits: int
    precision: float
    lift: float
    status: str
    reason: str = ""


def term_match(code, term, text):
    if code == "P0":
        return ALLOW_PHRASES[term].search(text)
    return term in text


def mine_item(code, judged, train_text, suspicions):
    positive = {key for key, items in judged.items() if is_positive(code, items)}
    base = len(positive) / len(judged) if judged else 0
    minimum = min(base + 0.20, 0.95)
    candidates = Counter()
    for key in positive:
        row = judged[key]
        evidence = [normalize(row["인용"]), normalize(row.get("중심인용", ""))]
        if code == "P0":
            found = {term for term in ALLOW_PHRASES if any(term_match(code, term, quote) for quote in evidence)}
        else:
            found = words(" ".join(evidence))
        candidates.update(found)

    records = []
    for term, count in sorted(candidates.items(), key=lambda item: (-item[1], item[0])):
        # Show P0 one-off phrases in the audit so an empty gate can be explained.
        if count < 2 and code != "P0":
            continue
        present = {key for key, text in train_text.items() if term_match(code, term, text)}
        samples = present & judged.keys()
        hits = len(samples & positive)
        precision = hits / len(samples) if samples else 0
        lift = precision / base if base else 0
        reason = ""
        if count < 2:
            status = "보류"
            reason = "허용 인용에 2회 미만"
        elif len(present) * 4 > len(train_text):
            status = "흔함"
        elif len(samples) < 3:
            status = "보류"
            reason = "판정 축제에 3회 미만"
        elif precision < minimum or lift <= 1:
            status = "빼기"
            reason = "맞은 비율 또는 가중치 기준 미달"
        elif term in suspicions:
            status = "의심"
            reason = suspicions[term]
        else:
            status = "남김"
        records.append(Candidate(term, count, len(present), len(samples), hits, precision, lift, status, reason))
    return base, records


def llm_stage(kind, items):
    if kind == "반려견" and items["P0"]["답"] != "허용":
        return "없음"
    best = max((STAGES.index(row["단계"]) for row in items.values() if "단계" in row), default=0)
    if kind == "혼자" and items["S5"]["답"] == "예":
        best = max(0, best - 1)
    return STAGES[best]


@dataclass
class Score:
    total: float = 0.0
    hits: dict = field(default_factory=dict)
    adjustments: list[str] = field(default_factory=list)
    exclusion: str = ""


def whole_event_rule(festival, pattern):
    overview = festival.fields.get("overview", "")
    program = festival.fields.get("program", "")
    # A target line under the first of multiple numbered programs is local to that program.
    headings = list(PROGRAM_HEADING.finditer(program))
    global_program = program[:headings[0].start()] if len(headings) > 1 else program
    return pattern.search(overview) or pattern.search(global_program)


def match_location(code, term, festival):
    for text, label, weight in ((festival.title, "제목", 3), (festival.first, "소개", 2), (festival.body, "본문", 1)):
        match = term_match(code, term, text)
        if match:
            return (match.group() if code == "P0" else term, label, weight)
    return None


def score_festival(kind, festival, retained, median, guards, subway):
    if kind == "가족" and festival.id in guards:
        return Score(exclusion="가족 가드레일")
    if kind in ("혼자", "연인", "친구") and whole_event_rule(festival, CHILD_ONLY):
        return Score(exclusion="축제 전체가 어린이·보호자 대상")
    if kind == "혼자" and whole_event_rule(festival, GROUP_ONLY):
        return Score(exclusion="축제 전체가 단체 참가만 허용")

    factor = min(1.0, sqrt(median / max(1, festival.raw_length)))
    score = Score(adjustments=[f"본문 ×{factor:.3f}"])
    if kind == "반려견":
        if match := PET_RESTRICT.search(festival.text):
            return Score(exclusion=f"출입 제한({match.group()})")
        permissions = [hit for row in retained["P0"] if (hit := match_location("P0", row.term, festival))]
        if not permissions:
            return Score(exclusion="P0 허용 문구 미확인")
        score.hits["P0"] = [(phrase, where, 0) for phrase, where, _ in permissions]
        score.total += 1
        score.adjustments.append("동반 허용 +1")

    for code in ITEMS[kind]:
        if code not in MULTIPLIERS:
            continue
        matches = []
        for row in retained[code]:
            if hit := match_location(code, row.term, festival):
                term, location, weight = hit
                value = row.lift * weight * (factor if location == "본문" else 1)
                matches.append((term, location, value))
        if matches:
            top = sorted(matches, key=lambda hit: (-hit[2], hit[0]))[:3]
            score.hits[code] = top
            score.total += sum(hit[2] for hit in top) * MULTIPLIERS[code]

    if kind == "가족":
        if kid_title := TITLE_KID.search(festival.title):
            score.total += 3
            score.adjustments.append(f"제목 {kid_title.group()} +3")
        # Keep the existing patterns and distinct snippets, without changing line boundaries.
        raw_text = "\n".join([festival.title, *festival.fields.values()])
        targets = {m.group() for m in KID_TARGET.finditer(raw_text) if not KID_FEE.search(m.group())}
        target_count = min(3, len(targets))
        if target_count:
            score.total += 2 * target_count
            score.adjustments.append(f"어린이 대상 {target_count}개 +{2 * target_count}")
    if kind == "혼자":
        distance = subway.get(festival.id)
        if distance is not None and distance <= 1000:
            score.total += 1.63
            score.adjustments.append(f"지하철 {distance}m +1.63")
        food = []
        for row in retained["S5"]:
            hit = match_location("S5", row.term, festival)
            if hit and hit[1] != "본문":
                food.append((hit[0], hit[1], 0))
        if food:
            score.hits["S5"] = food
            score.total *= 0.65
            score.adjustments.append("먹거리 중심 ×0.65")
    return score


def rank_key(key, scores, festivals):
    festival = festivals[key]
    days_from_start = abs((date.fromisoformat(festival.start) - RANK_DATE).days) if festival.start else float("inf")
    return (-scores[key].total, not festival.ongoing, days_from_start, key)


def measure(scores, labels, ranked):
    groups = {stage: [scores[key].total for key in labels if labels[key] == stage] for stage in STAGES}
    rates = []
    for high, low in PAIRS:
        above, below = groups[high], groups[low]
        pairs = len(above) * len(below)
        wins = sum(a > b for a in above for b in below)
        ties = sum(a == b for a in above for b in below)
        rates.append((wins, ties, pairs))
    ranked_labels = [labels[key] for key in ranked if key in labels]
    top = [(ranked_labels[:n].count("중심"), len(ranked_labels[:n])) for n in (20, 30)]
    return {stage: len(group) for stage, group in groups.items()}, rates, top


def experiment(suspicions):
    festivals = {raw["festival_id"]: Festival.from_raw(raw) for raw in read_json(FAMILY / "data/festivals.json")}
    meta = read_json(FAMILY / "data/split.json")
    split = meta["split"]
    train = {key for key, partition in split.items() if partition == "train"}
    assert festivals.keys() == split.keys() and set(split.values()) == {"train", "test"}
    assert meta["seed"] == 20261218 and len(train) == 600 and len(split) - len(train) == 292
    guards = set(meta["guardrail_family"])
    family, fa = load_judgments(FAMILY / "out", "b", ("가족",), festivals, train)
    # 12/19: B2 술 단어 6개를 판정 뒤에 보태서, 이미 판정받은 축제 중 새로 막힌 것은 읽은 뒤 뺌
    family = {k: v for k, v in family.items() if k not in guards}
    other, oa = load_judgments(ROOT / "out", "t", tuple(ITEMS)[1:], festivals, train)
    judgments = {"가족": {k: v["가족"] for k, v in family.items()}}
    judgments.update({kind: {k: v[kind] for k, v in other.items()} for kind in tuple(ITEMS)[1:]})
    train_text = {key: festivals[key].text for key in train}
    median = sorted(festivals[key].raw_length for key in train)[len(train) // 2]
    mined = {
        code: mine_item(code, {k: row[code] for k, row in judgments[kind].items()}, train_text, suspicions.get(code, {}))
        for kind, codes in ITEMS.items() for code in codes
    }
    retained = {code: [row for row in records if row.status == "남김"] for code, (_, records) in mined.items()}
    subway = read_json(ROOT / "subway_m.json")
    scores = {
        kind: {key: score_festival(kind, f, retained, median, guards, subway) for key, f in festivals.items()}
        for kind in ITEMS
    }
    labels = {kind: {key: llm_stage(kind, row) for key, row in judged.items()} for kind, judged in judgments.items()}
    rankings = {
        kind: sorted((k for k, score in rows.items() if not score.exclusion),
                     key=lambda k: rank_key(k, rows, festivals))
        for kind, rows in scores.items()
    }
    live = {kind: [key for key in ranked if festivals[key].in_season] for kind, ranked in rankings.items()}
    return festivals, judgments, (fa, oa), median, mined, scores, labels, rankings, live


def print_candidates(data):
    _, judgments, audits, median, mined, _, _, _, _ = data
    print(f"train length median: {median}")
    for audit in audits:
        print(audit.sizes, audit.checked, audit.invalid, audit.missing, audit.lowered)
        for failure in audit.failures[:10]:
            print(failure)
    for kind, codes in ITEMS.items():
        print(kind, len(judgments[kind]))
        for code in codes:
            base, records = mined[code]
            print(code, f"{base:.2%}", dict(Counter(r.status for r in records)))
            print(" / ".join(f"{r.term}({r.quotes},{r.hits}/{r.judged_count})" for r in records
                             if r.status in ("남김", "의심") or code == "P0"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--candidates", action="store_true", help="후보와 인용 검사 숫자를 화면에 출력")
    parser.add_argument("--output-dir", type=Path, default=ROOT / "out", help="새 결과 파일을 만들 기존 폴더")
    args = parser.parse_args()
    from review_types_1218 import SUSPICIONS
    data = experiment(SUSPICIONS)
    if args.candidates:
        print_candidates(data)
    else:
        from report_types_1218 import write_outputs
        write_outputs(args.output_dir, data)


if __name__ == "__main__":
    main()
