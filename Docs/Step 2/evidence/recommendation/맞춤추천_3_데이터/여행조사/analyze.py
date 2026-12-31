from itertools import combinations
from pathlib import Path

import numpy as np
import pandas as pd
import pyreadstat


ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "data" / "domestic_2025.sav"
OUT = ROOT / "out"
REASONS = [f"A3_{i}" for i in range(1, 4)]
ACTIVITIES = [f"A4_{i}" for i in range(1, 22)]
COMPANIONS = [f"A6B_{i}" for i in range(1, 13)]
AGE_CODES = [*range(201, 206), *range(301, 306)]
AGES = [f"MA6B_{i}" for i in AGE_CODES]
CHECKS = [f"D_TRA{i}_CHECK" for i in range(1, 7)]
TRIP_TYPES = [f"D_TRA{i}_CASE" for i in range(1, 7)]
GROUPS = ["혼자", "어린 자녀 동반", "연인", "친구", "그 외 가족", "기타"]
SECTIONS = {"activity": "참여 활동", "main_activity": "주된 활동", "reason": "선택 이유"}
SCOPES = {"all": "전체", "festival": "축제·이벤트 참가만"}
SMALL_N = 100
HIGH_INDEX = 1.3
LOW_INDEX = 0.7


def read_survey():
    _, metadata = pyreadstat.read_sav(SOURCE, metadataonly=True, user_missing=True)
    columns = [
        "ID", "국내_여행여부", "WT_DOM", "A6", "A6A", "A6C", "A4A",
        *CHECKS, *TRIP_TYPES, *REASONS, *ACTIVITIES, *COMPANIONS, *AGES,
    ]
    raw, _ = pyreadstat.read_sav(SOURCE, usecols=columns, user_missing=False)
    if raw["ID"].isna().any() or raw["ID"].eq("").any() or not raw["ID"].is_unique:
        raise ValueError("응답자 ID가 한 행에 하나씩 들어 있는지 확인하세요.")

    checks = raw[CHECKS].eq("Y")
    detail = raw["국내_여행여부"].eq(1)
    if not raw["국내_여행여부"].isin([1, 3]).all() or not checks.sum(axis=1).eq(detail).all():
        raise ValueError("상세 문항 대상과 여행 차수별 본설문 표시가 일치하는지 확인하세요.")
    selected_type = raw[TRIP_TYPES].where(checks.to_numpy()).max(axis=1).loc[detail]
    if not selected_type.isin([1, 2, 4]).all():
        raise ValueError("본설문이 표시된 국내여행 유형을 확인하세요.")

    valid_weight = np.isfinite(raw["WT_DOM"]) & raw["WT_DOM"].gt(0)
    valid_party = raw["A6"].ge(1) & raw["A6"].mod(1).eq(0)
    eligible = detail & valid_weight & valid_party
    trips = raw.loc[eligible].copy()
    trips["여행유형"] = selected_type.loc[eligible]
    info = {
        "rows": metadata.number_rows,
        "columns": metadata.number_columns,
        "no_detail": int((~detail).sum()),
        "bad_party": int((detail & ~valid_party).sum()),
        "bad_weight": int((detail & valid_party & ~valid_weight).sum()),
        "missing_ranges": bool(set(metadata.missing_ranges).intersection(columns)),
    }
    return trips, metadata, info


def group_trips(trips):
    relation = trips[COMPANIONS + AGES]
    young_child = relation.isin([201, 202, 301, 302]).any(axis=1)
    minor = trips["A6A"].ge(1) & trips["A6A"].mod(1).eq(0)
    flags = pd.DataFrame(
        {
            "혼자": trips["A6"].eq(1),
            "어린 자녀 동반": young_child | minor,
            "연인": relation.eq(8).any(axis=1),
            "친구": relation.eq(7).any(axis=1),
            "그 외 가족": relation.isin([*range(1, 7), *AGE_CODES]).any(axis=1),
            "기타": relation.isin(range(9, 13)).any(axis=1),
        },
        index=trips.index,
    )
    assigned = pd.Series(np.select([flags[name] for name in GROUPS], GROUPS, default="기타"), index=trips.index)
    return assigned, flags, minor & ~young_child


def weighted_percent(selected, valid, weights):
    denominator = weights.loc[valid].sum()
    return 100 * weights.loc[selected & valid].sum() / denominator if denominator > 0 else np.nan


def calculate_tables(trips, assigned, questions, festival):
    weights = trips["WT_DOM"]
    scope_masks = {"all": pd.Series(True, index=trips.index), "festival": festival}
    tables = {}
    samples = []
    for scope, in_scope in scope_masks.items():
        group_masks = {"전체": in_scope, **{name: in_scope & assigned.eq(name) for name in GROUPS}}
        sample_sizes = {name: int(mask.sum()) for name, mask in group_masks.items()}
        for name, mask in group_masks.items():
            valid_pet = mask & trips["A6C"].isin([1, 2, 3])
            pet = valid_pet & trips["A6C"].eq(3)
            samples.append({
                "범위": SCOPES[scope], "그룹": name, "표본 n": sample_sizes[name],
                "표본 표시": "표본 적음" if sample_sizes[name] < SMALL_N else "",
                "반려동물 문항 유효 n": int(valid_pet.sum()),
                "반려동물 동반 n": int(pet.sum()),
                "반려동물 동반 가중 %": weighted_percent(pet, valid_pet, weights),
            })
        for section, (answers, labels) in questions.items():
            rows = []
            valid_answer = answers.isin(list(labels)).any(axis=1)
            for code, label in labels.items():
                selected = answers.eq(code).any(axis=1)
                overall_pct = weighted_percent(selected, in_scope & valid_answer, weights)
                for name, mask in group_masks.items():
                    valid = mask & valid_answer
                    pct = weighted_percent(selected, valid, weights)
                    index = pct / overall_pct if overall_pct > 0 else np.nan
                    rows.append({
                        "그룹": name, "코드": code, "항목": label,
                        "그룹 표본 n": sample_sizes[name], "유효 분모 n": int(valid.sum()),
                        "응답 n": int((selected & valid).sum()), "가중 %": pct,
                        "전체 가중 %": overall_pct, "차이 (%p)": pct - overall_pct,
                        "특징 지수": index,
                        "지수 표시": "높음" if index >= HIGH_INDEX else "낮음" if index <= LOW_INDEX else "",
                        "표본 표시": "표본 적음" if sample_sizes[name] < SMALL_N else "",
                    })
            tables[scope, section] = pd.DataFrame(rows)
    return tables, pd.DataFrame(samples)


def calculate_overlap(trips, flags, festival):
    pairs = {
        (first, second): flags[first] & flags[second]
        for first, second in combinations(GROUPS, 2)
    }
    indicators = {("두 가지 이상", ""): flags.sum(axis=1).ge(2), **pairs}
    rows = []
    for (first, second), matched in indicators.items():
        for scope, in_scope in {"all": trips["A6"].notna(), "festival": festival}.items():
            rows.append({
                "범위": SCOPES[scope], "조건 1": first, "조건 2": second,
                "전체 n": int(in_scope.sum()), "겹침 n": int((matched & in_scope).sum()),
                "겹침 가중 %": weighted_percent(matched, in_scope, trips["WT_DOM"]),
            })
    return pd.DataFrame(rows)


def markdown_table(headings, rows):
    def line(cells):
        return "| " + " | ".join(str(cell).replace("|", r"\|") for cell in cells) + " |"

    return "\n".join([line(headings), line(["---"] * len(headings)), *(line(row) for row in rows)])


def report_rankings(scope, tables, samples):
    source = pd.concat([tables[scope, section].assign(문항=label) for section, label in SECTIONS.items()])
    text = []
    for group in GROUPS:
        n = samples.loc[(SCOPES[scope], group), "표본 n"]
        text.append(f"#### {group} (n={n:,})")
        if n < SMALL_N:
            text.append("표본 적음. 집계값은 CSV에서 확인할 수 있습니다.")
            continue
        group_rows = source.loc[source["그룹"].eq(group)]
        highs = group_rows.loc[group_rows["지수 표시"].eq("높음")].sort_values("차이 (%p)", ascending=False, kind="stable")
        lows = group_rows.loc[group_rows["지수 표시"].eq("낮음")].sort_values("차이 (%p)", kind="stable")
        ranks = []
        for direction, entries in [("높음", highs), ("낮음", lows)]:
            for rank, (_, row) in enumerate(entries.head(5).iterrows(), 1):
                ranks.append([
                    direction, rank, row["문항"], row["항목"],
                    f"{row['가중 %']:.2f}% / {row['전체 가중 %']:.2f}%",
                    f"{row['차이 (%p)']:+.2f}", f"{row['특징 지수']:.3f}", row["응답 n"],
                ])
        text.append(markdown_table(
            ["방향", "순위", "문항", "항목", "그룹 / 전체", "차이 (%p)", "지수", "응답 n"], ranks,
        ))
    return "\n\n".join(text)


def write_report(trips, metadata, info, festival, assigned, minor_only, questions, tables, samples, overlap):
    sample = samples.set_index(["범위", "그룹"])
    all_name, festival_name = SCOPES.values()
    names = ["전체", *GROUPS]
    group_rows = []
    for name in names:
        whole = sample.loc[(all_name, name)]
        subset = sample.loc[(festival_name, name)]
        group_rows.append([
            name, f"{whole['표본 n']:,}", f"{subset['표본 n']:,}", subset["표본 표시"],
        ])

    trip_types = []
    for code, label in metadata.variable_value_labels[TRIP_TYPES[0]].items():
        in_type = trips["여행유형"].eq(code)
        if in_type.any():
            trip_types.append([label, f"{in_type.sum():,}", f"{(in_type & festival).sum():,}"])

    overlap_counts = overlap.pivot(index=["조건 1", "조건 2"], columns="범위", values="겹침 n")
    ranked_overlaps = overlap_counts.sort_values(all_name, ascending=False).head(5)
    overlap_rows = [
        (first + (f" + {second}" if second else ""), f"{row[all_name]:,}", f"{row[festival_name]:,}")
        for (first, second), row in ranked_overlaps.iterrows()
    ]
    lover_friend = overlap_counts.loc[("연인", "친구")]
    age_only = minor_only & assigned.eq("어린 자녀 동반")

    missing = []
    for section, (answers, labels) in questions.items():
        invalid = ~answers.isin(list(labels)).any(axis=1)
        missing.append(f"{SECTIONS[section]} {invalid.sum():,}건")
    partial_reasons = trips[REASONS].isin(list(questions["reason"][1])).sum(axis=1).between(1, 2).sum()
    invalid_slots = sum(
        int((answers.notna() & ~answers.isin(list(labels))).sum().sum()) for answers, labels in questions.values()
    )
    pet_all = sample.loc[(all_name, "전체")]
    pet_festival = sample.loc[(festival_name, "전체")]

    def evidence(scope, section, group, code, short_label):
        frame = tables[scope, section]
        row = frame.loc[frame["그룹"].eq(group) & frame["코드"].eq(code)].iloc[0]
        return (
            f"{short_label} {row['가중 %']:.1f}% (해당 범위 전체 {row['전체 가중 %']:.1f}%, "
            f"응답 {row['응답 n']:,}건)"
        )

    family_programs = evidence("festival", "reason", "어린 자녀 동반", 10, "체험 프로그램 유무")
    family_education = evidence("festival", "reason", "어린 자녀 동반", 13, "교육성")
    family_food = evidence("festival", "main_activity", "그 외 가족", 2, "주된 활동이 음식관광")
    friend_nature = evidence("festival", "main_activity", "친구", 1, "주된 활동이 자연·풍경 감상")
    lover_venue = evidence("all", "activity", "연인", 16, "공연장·드라마/영화 촬영지 방문")
    lover_park = evidence("all", "activity", "연인", 5, "테마파크·놀이시설·동식물원 방문")
    solo_transit = evidence("all", "reason", "혼자", 9, "교통편을 선택 이유로 응답")
    recommendation_rows = [
        ["가족", f"축제 참가 여행에서 어린 자녀 동반은 {family_programs}, {family_education}. 그 외 가족은 {family_food}. 어린이 체험과 먹거리 정보가 후보입니다.", "어린이 체험을 축제 현장에서 했는지, 자녀 연령별로 어떤 프로그램이 좋았는지 확인할 수 없습니다."],
        ["친구", f"축제 참가 여행에서 {friend_nature}. 축제 주변의 풍경을 함께 안내하는 기준이 후보입니다.", "친구가 축제에서 공연이나 유흥을 선호한다고 볼 근거는 부족합니다."],
        ["연인", f"전체 여행에서 {lover_venue}, {lover_park}. 주변 볼거리와 즐길 거리 정보가 후보입니다.", f"축제 참가 표본은 {sample.loc[(festival_name, '연인'), '표본 n']:,}건입니다. 데이트 분위기나 야간 프로그램 선호는 확인할 수 없습니다."],
        ["반려견", f"`A6C=3`인 반려동물 동반은 전체 {pet_all['반려동물 동반 n']:,}건, 축제 참가 중 {pet_festival['반려동물 동반 n']:,}건입니다. 반려동물 동반 여행의 존재를 확인할 수 있습니다.", "동물 종류와 축제 현장 입장 여부는 조사 항목에서 확인할 수 없습니다. 반려견 입장 정책이나 시설 추천에 필요한 근거는 확보하지 못했습니다."],
        ["혼자", f"전체 여행에서 {solo_transit}. 교통편 안내가 후보입니다.", f"축제 참가 표본은 {sample.loc[(festival_name, '혼자'), '표본 n']:,}건입니다. 혼자 온 사람의 축제 프로그램 선호는 확인할 수 없습니다."],
    ]

    report = f"""# 2025 국민여행조사 국내여행 | 동반자별 활동과 여행지 선택 이유

## 1. 무엇을 집계했나

원자료는 **응답자 1명당 1행**이고 ID가 모두 다릅니다. {info['rows']:,}행·{info['columns']:,}열 중 본설문 대상 국내여행 한 건의 상세 문항을 분석할 수 있는 응답자는 **{len(trips):,}명**입니다. 이 분석에서 n은 응답자가 답한 상세 여행 건수입니다. 코드북의 `D_TRA1`~`D_TRA6`에는 차수별 여행 내역이 있고, `D_TRA*_CHECK`의 `Y`가 상세 문항이 연결된 차수를 표시합니다. 원자료에서 상세 응답자마다 `Y`가 하나씩 있음을 확인했습니다. 둘 이상의 여행이 있을 때 본설문 여행을 고르는 기준은 제공된 코드북에서 확인하지 못했습니다.

코드북의 차수별 여행 유형과 SAV 값 라벨을 대조했습니다. A 문항은 아래와 같이 관광·휴양 활동이 있는 세 종류의 여행을 다룹니다. `국내_여행여부=1`이 본설문 대상과 일치합니다. 코드북 표지는 2025년이고 일부 본문 머리글은 2024년으로 표기돼 있습니다. [코드북 14~31쪽, 34~37쪽, 50쪽](../data/codebook2025.pdf)

{markdown_table(['상세 응답 여행 유형', '전체 n', '축제·이벤트 참가 n'], trip_types)}

**전체**는 상세 국내여행 {len(trips):,}건입니다. **축제·이벤트 참가만**은 참여 활동의 `A4_11=11`인 {festival.sum():,}건입니다. 원자료에서 활동은 항목별 열에 선택한 코드나 빈칸으로 저장됐고, 활동 코드 11이 기록된 행은 모두 `A4_11=11`과 일치했습니다. 축제 참가 여행에는 다른 활동을 주된 활동으로 고른 여행도 포함됩니다.

## 2. 동반자는 어떻게 나눴나

위에서 아래 순서로 처음 해당하는 그룹에 한 번 배정했습니다. `A6`은 응답자 본인을 포함한 사람 수입니다.

1. **혼자** — `A6=1`.
2. **어린 자녀 동반** — 미취학·초등 자녀(`201`, `202`) 또는 같은 나이대의 손자녀(`301`, `302`)가 있거나 `A6A`의 만 15세 미만 일행이 1명 이상. `A6A` 조건만 충족해서 이 그룹에 들어간 여행은 전체 {age_only.sum():,}건, 축제 참가 {(age_only & festival).sum():,}건입니다. 만 15세 미만 일행이 누구의 자녀인지는 `A6A`로 알 수 없습니다.
3. **연인** — 동반자 관계에 코드 `8`이 있음.
4. **친구** — 동반자 관계에 코드 `7`이 있음.
5. **그 외 가족** — 배우자·자녀·손자녀·부모·조부모·형제자매 중 하나 이상이 있음. 앞 순위에 배정된 여행은 이 그룹에서 빠집니다.
6. **기타** — 앞 조건에 해당하지 않는 동료·친목단체·학교단체·기타 관계 등이 포함됩니다.

관계 코드는 `A6B_1`~`A6B_12`, 자녀·손자녀의 나이대는 `MA6B_201`~`205`, `MA6B_301`~`305`에서 확인했습니다. `A6C`는 반려동물 동반 여부를 묻고 코드 `3`이 동반입니다. 사람 동반자 그룹과 겹칠 수 있습니다.

### 가중 전 표본 수

{markdown_table(['그룹', '전체 n', '축제·이벤트 참가 n', '축제 표본 표시'], group_rows)}

### 배정 전 조건 겹침

배정 전 관계 조건으로 셌습니다. 어린 자녀와 가족처럼 정의상 자주 겹치는 조건도 있습니다. 두 조건씩 센 표에서 한 여행이 여러 줄에 포함될 수 있습니다. 전체에서는 연인과 친구를 모두 동반한 여행이 **{lover_friend[all_name]:,}건**, 축제 참가만 보면 **{lover_friend[festival_name]:,}건**이었습니다. 모든 조합은 [overlap.csv](overlap.csv)에서 볼 수 있습니다.

{markdown_table(['배정 전 조건', '전체 겹침 n', '축제·이벤트 참가 겹침 n'], overlap_rows)}

## 3. 무엇이 높고 낮았나

- **가중 %**는 해당 항목을 고른 여행의 `WT_DOM` 합계를 해당 문항에 유효하게 응답한 여행의 `WT_DOM` 합계로 나눈 비율입니다. `그룹 표본 n`, 문항별 `유효 분모 n`, 항목별 `응답 n`은 모두 가중 전 건수입니다.
- 참여 활동과 여행지 선택 이유는 여행 한 건당 같은 항목을 한 번 셌습니다. 선택 이유는 `A3_1`~`A3_3` 중 하나라도 해당하면 포함했습니다. 주된 활동 `A4A`는 단일 응답입니다.
- 상세 문항 대상이 아닌 {info['no_detail']:,}행은 분석에서 제외했습니다. 본설문 대상 중 인원수가 비어 있거나 유효하지 않은 경우는 {info['bad_party']:,}건, 인원수 확인 후 가중치가 비어 있거나 유효하지 않은 경우는 {info['bad_weight']:,}건입니다. 분석 변수에 SAV 사용자 결측 코드 범위가 {'등록돼 있어 결측으로 읽었습니다' if info['missing_ranges'] else '등록돼 있지 않았습니다'}. 활동·이유·주된 활동에서 값 라벨 범위를 벗어난 비어 있지 않은 칸은 {invalid_slots:,}개입니다.
- 문항에 유효한 값이 하나라도 있으면, 해당 항목의 빈칸은 선택하지 않은 것으로 셌습니다. 이유를 1~2개만 응답한 여행은 {partial_reasons:,}건입니다. 유효 응답이 없는 여행은 해당 문항의 분모에서 뺐습니다. 분석 여행 중 해당 건수는 {', '.join(missing)}입니다. 동반자·나이대의 빈 선택 칸은 그 조건을 충족하지 않은 것으로 처리했고, `A6A=0`은 유효합니다. 혼자 응답에는 `A6A`와 동반자 관계 문항이 적용되지 않습니다.
- **특징 지수**는 같은 범위의 그룹 가중 % ÷ 전체 가중 %입니다. 축제 표의 전체 기준은 축제 참가 {festival.sum():,}건입니다. 지수가 {HIGH_INDEX} 이상이면 **높음**, {LOW_INDEX} 이하면 **낮음**입니다. 전체 비율이 0이면 지수를 비워 두었습니다. 판정에는 반올림하기 전 지수를 썼습니다.
- 각 그룹에서 지수 기준을 충족한 항목을 추린 뒤, 가중 비율의 차이(%p)가 큰 순서로 높은 항목과 낮은 항목을 각각 최대 5개 실었습니다. 같은 활동이 참여 항목과 주된 활동에 각각 나올 수 있습니다. 표본이 {SMALL_N}건 미만인 그룹은 순위를 제시하거나 해석하지 않았습니다.

### 전체

{report_rankings('all', tables, sample)}

### 축제·이벤트 참가만

{report_rankings('festival', tables, sample)}

## 4. 축제 맞춤 추천에 가져갈 수 있는 후보

{markdown_table(['추천 유형', '조사에서 확인된 경향과 후보', '이 자료로 판단하기 어려운 점'], recommendation_rows)}

## 5. 이 자료의 한계

- 여행지 선택 이유는 여행 지역에 대한 답변입니다. 축제 이름이나 축제 자체를 고른 이유는 확인할 수 없습니다. 여행 중 했던 활동이 축제 현장에서 이뤄졌는지, 축제가 여행의 목적이었는지도 알 수 없습니다.
- 연인·혼자·기타의 축제 참가 표본과 반려동물 동반 축제 표본이 작습니다. 전체 여행에서는 친지 방문과 출장·업무 여행도 섞여 있어 가족 방문이나 회의 같은 결과가 축제 취향을 보여 주지는 않습니다.
- 활동·이유는 여러 항목을 고를 수 있어 비율 합이 100%를 넘을 수 있습니다. 드문 항목은 전체 비율이 낮아 몇 건으로도 지수가 크게 움직일 수 있습니다. 지수와 차이는 관찰된 차이이며 통계적 유의성은 검정하지 않았습니다. 그룹 간 연령이나 여행 목적 차이도 보정하지 않았습니다.

## 집계표 파일

- 전체 여행 [활동](all_activity.csv), [주된 활동](all_main_activity.csv), [선택 이유](all_reason.csv)
- 축제·이벤트 참가 여행 [활동](festival_activity.csv), [주된 활동](festival_main_activity.csv), [선택 이유](festival_reason.csv)
- [그룹별 표본 수와 반려동물 동반](samples.csv), [배정 전 동반자 조건 겹침](overlap.csv)
- 재실행은 작업 폴더에서 `.venv/bin/python analyze.py`로 합니다.
"""
    (OUT / "report.md").write_text(report, encoding="utf-8")


def main():
    trips, metadata, info = read_survey()
    assigned, flags, minor_only = group_trips(trips)
    labels = metadata.variable_value_labels
    questions = {
        "activity": (trips[ACTIVITIES], {int(k): v for k, v in labels["A4_1"].items()}),
        "main_activity": (trips[["A4A"]], {int(k): v for k, v in labels["A4A"].items()}),
        "reason": (trips[REASONS], {int(k): v for k, v in labels["A3_1"].items()}),
    }
    festival = trips["A4_11"].eq(11)
    if not festival.equals(trips[ACTIVITIES].eq(11).any(axis=1)):
        raise ValueError("활동 코드 11이 들어 있는 열을 확인하세요.")

    tables, samples = calculate_tables(trips, assigned, questions, festival)
    overlap = calculate_overlap(trips, flags, festival)
    OUT.mkdir(exist_ok=True)
    for (scope, section), table in tables.items():
        table.to_csv(OUT / f"{scope}_{section}.csv", index=False, encoding="utf-8-sig", float_format="%.8f")
    samples.to_csv(OUT / "samples.csv", index=False, encoding="utf-8-sig", float_format="%.8f")
    overlap.to_csv(OUT / "overlap.csv", index=False, encoding="utf-8-sig", float_format="%.8f")
    write_report(trips, metadata, info, festival, assigned, minor_only, questions, tables, samples, overlap)


if __name__ == "__main__":
    main()
