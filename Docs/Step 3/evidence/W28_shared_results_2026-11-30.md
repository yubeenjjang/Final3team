# 11/30 W28 추가 공유 결과

> 이 파일은 다영님이 대화에 붙인 `mismatch_fixed`·`valid_first` JSON에서 **필요한 필드만 발췌**하고, `source_fixed`는 앞서 기록된 공유 출력 요약을 옮긴 것이다. 터미널 출력 전체를 복원한 파일이 아니다. 축제 도구 응답은 고정 모의 값이며 모델 판단만 `--live` 실행에서 실제 호출했다.

## ID 불일치 후 수정 — 대화에 공유된 JSON 발췌

- 실행 명령: `"$test_dir/venv/bin/python" -m agents.check_reflection_live --live --scenario mismatch_fixed`
- 실행 기준: 맥북에서 확인한 `dayoung 946459f`, Python 3.14.7

```text
"run_id": "d130beb0-b5d0-4f02-a6fb-222f9cd166b2"
"executed_at": "2026-11-30T00:51:58.207418+00:00"
"scenario": "mismatch_fixed"
"model": "gpt-6.2-sol"
"first_response_is_mock": true
"model_hinted_issue": false
baseline: outcome=unavailable, tool_calls=1, elapsed_ms=25.47, valid_answer=false
first_evidence: festival_id=F02, source=tourapi, last_synced_at=2026-11-26T09:00:00+09:00
judge_decision: decision=recheck, reason=id_mismatch, total_tokens=501
tool_calls: get_festival(F01) -> search_festivals(q="시험 축제", region="SEOUL", date_from="2026-11-26", date_to="2026-11-26", status="ongoing") -> get_festival(F01)
final: outcome=answered, evidence.festival_id=F01, elapsed_ms=3863.01, final_valid_answer=true
"passed": true
"improved_valid_answer": true
```

모델은 첫 응답 ID F02와 요청 ID F01의 불일치를 설명했다. 수정 후 F01의 출처 `tourapi`와 갱신 시각 `2026-11-26T09:00:00+09:00`을 근거로 답했다. 위 요약 줄은 여러 JSON 필드를 한 줄로 정리한 것이며 출력 원문 한 줄을 그대로 복사한 표기는 아니다.

## 처음부터 정상 — 대화에 공유된 JSON 발췌

- 실행 명령: `"$test_dir/venv/bin/python" -m agents.check_reflection_live --scenario valid_first`
- 실행 기준: 맥북에서 확인한 `dayoung 946459f`, Python 3.14.7

```text
"run_id": "9f974bb9-9abe-4586-82c7-7832f0850e88"
"executed_at": "2026-11-30T00:51:58.570777+00:00"
"scenario": "valid_first"
"model": null
"first_response_is_mock": true
baseline: outcome=answered, evidence.festival_id=F01, tool_calls=1, elapsed_ms=4.55, valid_answer=true
reflection: judge_used=false, first_issue=null, final_reason=first_evidence_valid
final: outcome=answered, evidence.festival_id=F01, tool_calls=1, elapsed_ms=3.2, final_valid_answer=true
"passed": true
"improved_valid_answer": false
```

첫 근거의 출처는 `tourapi`, 갱신 시각은 `2026-11-26T09:00:00+09:00`이었다. `judge_used=false`이므로 이 사례는 모델의 판단 정확도가 아니라 불필요한 재확인을 하지 않았는지 확인한 결과다.

## 출처 누락 후 수정 — 앞선 공유 출력의 기록 요약

이 사례의 **터미널 원출력 전체는 현재 저장소에 없다.** 아래는 [W28 시험 기록](../W28_Festival_자기성찰_시험준비.md)에 먼저 반영해 둔 공유 결과이며 원문 전사가 아니다.

| 항목 | 기록된 값 |
|---|---|
| 실행 명령 | `"$test_dir/venv/bin/python" -m agents.check_reflection_live --live --scenario source_fixed` |
| 코드·모델 | `dayoung 420a2d2`, `gpt-6.2-sol` |
| 실행 시각·ID | `2026-11-30T00:36:51.410953+00:00`, `dd9fddf2-9329-43a2-a0ef-b49f5564e4dd` |
| 첫 응답 | F01, 출처 `null` 주입. 모델에 오류명 힌트 없음 |
| B0 | `unavailable`, 도구 1회, 25.34ms, 유효 답변 아님 |
| A1 | 모델 `recheck/source_missing` → 원조건 검색·F01 상세 재조회 → 출처 `tourapi`로 `answered`, 도구 3회, 4297.34ms |
| 모델 사용량·판정 | 입력 376·출력 118·합계 494토큰, `passed=true`, `improved_valid_answer=true` |

이 세 건 모두 단발 고정 모의 도구 시험이다. 실제 축제 API나 반복 성공률의 증거로 사용하지 않는다.
