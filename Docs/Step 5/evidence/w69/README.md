# W69 데이터 미지원·지연·오류·Auto-Healing 상태 검증 결과

**이 문서는** WBS W69(R04 한태경 / R03 권오현, 12/21–12/23)의 시험 결과표입니다. 수용 테스트 설계서 7.4절이 W69에 배정한 시험 57개를 다섯 묶음으로 나눠, 시험마다 무엇으로 확인했는지와 결과를 적습니다.

- **먼저 볼 곳:** 1절 한눈 표 → 결과가 "실패·차단"인 행 → 4절 결함
- **시험 정의:** [수용 테스트 설계서](../../놀다가_수용_테스트_설계서.md) 3·6·7·8.3절, TC·DEMO-TC·DATA-TC 원래 정의는 [요구사항 시험 상세](../../../Step%201/놀다가_요구사항_시험_상세.md)
- **원자료:** 이 폴더 `runs/r1_60886564/summary.json`(실행별 통과 수와 실패한 시험 이름). 화면 캡처·실호출 기록은 12/22~23 실행 뒤 `runs/`에 더합니다

| 항목 | 값 |
|---|---|
| 기준 커밋 | main `8615fc6d`(12/21 15:33, Auto-Healing 통합). 1차 자동 시험은 `60886564`에서 했고, `8615fc6d`에서 다시 돌려 같은 결과를 확인함(3절). 바뀌면 행마다 적음 |
| 기본 조건 | 모의 공급원·모의 판단. 실제 공급원 호출은 따로 표시(`실호출`) |
| 시험 DB | 일회용 PostgreSQL 17(pgvector), 마이그레이션 040. 데이터가 있는 DB는 쓰지 않음 |

## 칸 읽는 법

- **확인 방법**: `자동`(기존 pytest), `화면`(브라우저 확인·캡처), `API`(요청·응답 기록), `실호출`(실제 공급원 키 사용), `재사용`(다른 W 시험 기록을 그대로 씀, 출처 적음)
- **결과**: 통과 / 실패 / 일부(확인한 범위만 통과) / 차단(필요한 기능·커밋이 없어 못 함) / 해당 없음(제품 범위 밖, 결정 근거 적음) / 미시험
- **통과와 일부를 가르는 기준:** 시험 정의의 확인 항목을 모두 이 기준 커밋에서 확인했으면 "통과"입니다. 자동 시험으로 일부만 확인했고 화면·실호출·다른 커밋 확인이 남았으면 "일부"로 두고, 남은 것을 비고 끝에 적습니다.
- **막음**(4절): 그 결함 때문에 다음 작업(W70 통합 시험)을 시작할 수 없으면 "예"입니다.

## 용어

- **W번호**: 팀 WBS 작업 번호. W69 = 이 시험, W70 = 다음 단계 전체 통합 시험(12/23~28), W54 = 보안 시험, W51 = 귀가 Auto-Healing 비교 실험, W106 = 귀가 부하 도구
- **R번호**: 역할. R01 정예진(화면), R02 한다영(Agent), R03 권오현(백엔드 API), R04 한태경(QA), R06 신유빈(팀장·인프라)
- **A번호**: API 번호(`Docs/Step 2/API_설계문서.md`). A15~A19 = Auto-Healing 관리자 API(사건 조회 A15, 진단 지표 A16, 복구 계획 제출 A19), A04 = 귀가 경로 요청, A06 = 챗봇 질문. A-2는 귀가 지연 장애 유형 이름
- **B1**: 모델 대신 미리 정한 규칙으로 하는 복구 판단. 모델(A1)이 실패하면 B1으로 넘어갑니다
- **`unsupported`·`unverified`**: 지원하지 않는 지역·자료 / 아직 검증하지 않은 자료. 화면에는 "미지원", "확인 전"으로 보여야 합니다
- **`POLICY_CHANGED`**: 복구 계획을 예약한 뒤 정책이 바뀌어 실행 직전에 취소된 경우의 기록 코드

## 1. 한눈 표

| 묶음 | 시험 수 | 통과 | 일부 | 실패 | 차단 | 해당 없음 | 미시험 |
|---|---|---|---|---|---|---|---|
| ① 수집·데이터 품질 | 8 |  | 8 |  |  |  |  |
| ② 축제 정보 화면 | 13 |  | 4 |  |  |  | 9 |
| ③ 데이터 범위 | 7 |  | 3 |  |  |  | 4 |
| ④ Auto-Healing 상태 | 27 | 10 | 5 |  |  |  | 12 |
| ⑤ 장애 격리 | 2 |  | 1 |  |  |  | 1 |
| 합계 | 57 | 10 | 21 | 0 | 0 | 0 | 26 |

## 2. 시험별 결과

### ① 수집·데이터 품질

| 시험 | 확인할 것 | 확인 방법 | 결과 | 비고 |
|---|---|---|---|---|
| TC-01 | TourAPI 축제 목록 실제 조회, 수집 상태 기록(시도·성공 시각·건수) | 실호출 + 자동 | 일부 | 자동 통과: 키 없음·5xx 1회 재시도·키 가림(`ingestion/test_i1_tourapi_client`), 수집 보고·실패 종료(`test_i8_collect`), 수집 기록 조회(`api/test_admin_api_integration_status`). 실제 TourAPI 호출 남음 |
| TC-02 | 여러 페이지 수집, 누락·중복 0, 공통 필드·원본 링크 | 자동 | 일부 | 자동 통과: 모든 페이지 순회(`test_I2_lists_all_pages`), 공통 필드(`test_I3_record_fields`), 재실행 갱신·이력(`test_I10_*`). 실제 원본·DB 표본 10건 대조 남음 |
| TC-03 | 두 공급원 병합, 같은 축제 후보 탐지·충돌 기록 | 자동 | 일부 | 자동 통과: 서울 문화행사 병합·빈칸 채움·애매한 후보 격리·동시 수집 격리 1건(`ingestion/test_seoul_culture_db` `test_src2_*`). 실제 두 공급원 자료 확인 남음 |
| TC-04 | 같은 수집 재실행 때 중복 없이 갱신, 관심·후기 참조 유지 | 자동(DB) | 일부 | 자동 통과(DB): 재실행 업서트·변경 칸만 이력(`test_I10_*`), 관리자 취소가 재수집 뒤에도 유지(`test_W100_*`). 관심·후기 참조 유지는 따로 확인 필요 |
| TC-05 | 날짜 역전·좌표 누락·취소 행사 보류, 빈 응답·스키마·인증·한도 오류 감지 | 자동 | 일부 | 자동 통과: 날짜·좌표 범위·공개 조건(`test_I5_*`·`test_I7_*`), 빈 응답·오류(`test_I2_*`), 키 없음, 한도 900건(`test_I8_detail_quota_*`). 화면에서 마커 제외 확인 남음 |
| TC-35 | 수집 실패 중 기존 목록 유지, 일부 페이지 실패분 반영 0 | 자동 + 화면 | 일부 | 자동 통과(DB): 목록 실패 시 실패 작업 기록(`test_I10_collect_list_error_records_failed_job`), 상세 오류 때 저장값 유지(`test_I11_detail_error_keeps_saved_details_and_can_retry`). 화면의 마지막 갱신 시각·지연 표시 남음 |
| TC-36 | 중복·일정 충돌은 검토 대기열, 자동 덮어쓰기 0 | 자동(DB) + 화면 | 일부 | 자동 통과(DB): 매칭 실패·애매한 후보는 격리, 공개 API에서 숨김(`test_src2_*`), 검토 대기열 권한·동시 처리(`api/test_admin_review_postgres`). 관리자 화면 확인 남음 |
| AT-08 | 수집 대시보드 건수·시각이 수집 기록과 일치, 일반 회원 거절 | API + 화면 | 일부 | 자동 통과: 관리자만 조회, 수집 이력·공급원 결과(`api/test_admin_api_integration_status`). 대시보드 화면과 실제 수집 기록 대조 남음 |

### ② 축제 정보 화면

| 시험 | 확인할 것 | 확인 방법 | 결과 | 비고 |
|---|---|---|---|---|
| TC-06 | 지도 마커·목록 카드 같은 축제 집합, 좌표 없는 축제는 목록에만 | 화면 | 미시험 | |
| TC-07 | 지역 검색·필터 | 화면 | 미시험 | |
| TC-08 | 진행·예정·종료 기간 필터 | 화면 | 미시험 | |
| TC-09 | 카드·마커 선택 → 같은 ID 상세·공식 링크 | 화면 | 미시험 | |
| TC-10 | 서울 혼잡 단계·기준 시각·추정 인구 | 실호출 + 화면 | 미시험 | |
| TC-11 | 현재와 12시간 전망 구분 | 실호출 + 화면 | 미시험 | |
| TC-12 | 서울 밖·미매핑 축제는 상세 유지, "혼잡도 미지원" | 화면 | 일부 | 자동 통과: 서울 밖·미매핑은 공급원 호출 없이 `unsupported`(`crowd/test_seoul_crowd` `test_P1_unsupported_*`), 혼잡 미지원이어도 귀가 유지(`integration/test_screen_degraded_flows` `test_I13_crowd_unsupported_*`). 화면 문구 남음 |
| TC-13 | 혼잡 "높음"이어도 위험·통제 확정 문구 0 | 자동 + 화면 | 미시험 | |
| TC-14 | 평소 대비 원본 필드가 없으면 비교 지표 만들지 않음 | 자동 | 미시험 | |
| TC-15 | 날씨 출처·발표·예보 시각 구분, 지연 값을 최신으로 표시 0 | 실호출 + 자동 | 일부 | 자동 통과: 격자 변환·캐시, 지연·일부 예보 실패, 키 비노출(`festival_info/test_festival_info` `test_weather_*`), 날씨 오류여도 귀가 유지(`test_I13_weather_*`). 실제 기상청 호출·화면 남음 |
| TC-16 | 시설 7종 카테고리, 병원 출처, 보관함·약국 보류 | 자동 + 화면 | 일부 | 자동 통과: 시설 카테고리·거리 제한·미지원, 검증 전 `unverified`, 병원 대체 조회(`festival_info/test_facilities`). 화면 남음 |
| TC-17 | 식당·카페·편의점 주변 검색, 출처 | 실호출 + 화면 | 미시험 | |
| TC-18 | 통제·무정차 공지 구간·시간·출처, 미확인 시 확정 문구 0 | 자동 + 화면 | 일부 | 자동 통과: 공지 유효 기간 경계·출처·검토 필요(`api/test_notices`), 공지 DB 오류여도 귀가 유지(`test_I13_notice_db_*`). 화면 문구 남음 |

### ③ 데이터 범위

| 시험 | 확인할 것 | 확인 방법 | 결과 | 비고 |
|---|---|---|---|---|
| DATA-TC-01 | 전국 축제·가는 길·날씨·버스·돌발·방문 예측 지역 범위 | 실호출 | 미시험 | 가는 길은 TMAP(팀 하루 10회), 팀 공지 뒤 |
| DATA-TC-02 | 서울 전용 자료는 서울만, 미매핑 `unsupported`, 검증 전 `unverified` | 자동 + 화면 | 일부 | 자동 통과: 서울 혼잡 미매핑 `unsupported`, 시설 `unverified`·서울 메타데이터 유지. 화면 남음 |
| DATA-TC-03 | 서울 밖 축제는 전국 공통 자료 유지, 서울 전용 자료 `unsupported` | 화면 | 미시험 | |
| DATA-TC-04 | 소개·입장료·시설은 실제 원본·좌표만 | 자동 + 화면 | 미시험 | |
| DATA-TC-05 | 귀가 경로 `area_evidence`·`mode_evidence` 구분 | 자동 | 일부 | 자동 통과: 귀가 경로 `area_evidence`·`mode_evidence`(`routes/test_bus_crowding*`, `api/test_step2_routes`). 실제 경로 남음 |
| DATA-TC-06 | 방문 집중 예측과 현재 혼잡 라벨·색·시간 분리 | 화면 | 미시험 | |
| DATA-TC-07 | API 지역 필드·경로·사건 키·테이블 관계 | 자동(DB) | 일부 | 자동 통과(DB): 마이그레이션 001~040 새 DB 적용, DB 시험 전체. API 지역 필드 대조는 남음 |

### ④ Auto-Healing 상태

| 시험 | 확인할 것 | 확인 방법 | 결과 | 비고 |
|---|---|---|---|---|
| HEAL-TC-01 | 모의 사건 감지, 30초 관측값·근거 ID, A15 조회 | 자동(DB) | 통과 | 자동(DB): 지표 기록 재시도 안전·A16에서 조회, 감지가 기존 행 연결·근거 구간 유지, 동시 감지 1건만(`api/test_healing_postgres`) |
| HEAL-TC-02 | A16 진단 입력, 10초 지표·대표 지표 ID | 자동(DB) | 통과 | 자동(DB): 30초 창 3개 집계, 직전 정상 구간 기준선, 빠진 창·중복 창 처리(`test_diagnosis_*`) |
| HEAL-TC-03 | A16 구간 24시간 초과·역순·다른 시험 사건 → 422 | 자동 | 통과 | 자동: 잘못된 구간·조회 거부(`test_record_route_metric_rejects_invalid_windows`, `test_metrics_rejects_invalid_query`, `test_metrics_caps_long_default_period`) |
| HEAL-TC-04 | A19 같은 키 재제출·다른 본문 409·진행 중 계획 409 | 자동(DB) | 통과 | 자동(DB): 같은 계획 재제출 재생, 동시 제출 1건만, 같은 실행 두 계획 거부(`test_a19_agent_submission_reserves_and_replays_one_plan`, `test_concurrent_submissions`, `test_a19_agent_run_cannot_submit_two_plans_concurrently`) |
| HEAL-TC-05 | 금지 조치·시도 소진·시간 초과·근거 없음·남의 실행 ID 거부 | 자동(DB) | 통과 | 자동(DB): 거부·결정 기록에 실행 0(`test_rejections_and_decisions_without_execution`), 시도 한도·정책 재확인(`test_attempt_budget_and_policy_recheck`), 완료된 Recovery 실행만(`test_a19_agent_submission_requires_completed_recovery_*`). 이 판정은 main `60886564` 시험만으로 냅니다. 참고로 Healing 워커가 실제로 제출하는 경로는 SEC-05 ⓐ(`86bbd33a`, 아직 main 밖, `Docs/Step 4/evidence/w72_sec05_sec08`)에서도 같은 거부를 확인 |
| HEAL-TC-06 | 정책 변경 예약 취소(`POLICY_CHANGED`), 실행기 재시작 뒤 같은 시도로 적용 | 자동(DB) | 통과 | 자동(DB, `8615fc6d`): 정책이 바뀌면 예약이 취소되고 `POLICY_CHANGED`로 남음·적용 0(`api/test_healing_postgres` `test_attempt_budget_and_policy_recheck`, `test_can_close_after_unapplied_retry`), 실행기·워커 재시작 뒤 같은 시도·적용 시각 유지(`healing/test_w49_w50_step5_3_reconcile` `test_claimed_toggle_keeps_original_application_time_after_restart`, `test_w49_w50_step3_worker` `test_step3_worker_restart_reuses_checkpoint_*`, `test_w49_w50_step4_continuous` `test_step4_redis_flush_restores_toggle_from_db_active_attempt`) |
| HEAL-TC-07 | 비로그인·일반 회원 A15·A16·A18·A19 → 401·403 | 재사용 | 통과 | 재사용: W54 통과 기록(가드레일 설계서 `Docs/Step 4/놀다가_AI_보안_가드레일_설계서.md` 6.0절). 이번 실행에서도 권한 시험(`test_requires_operator_or_admin`, `test_http_auth_and_reservation_rls`) 통과 / W54 통과 기록 |
| HEAL-TC-08 | 감지→진단→예약→적용→재검증(→원복) 타임라인, 관리자 화면 일치 | 자동(DB) + 화면 | 일부 | 자동(DB): A-2 감지→진단→예약 전체(`test_a2_end_to_end`), 원복 인계(`test_rollback_handoff_and_trusted_agent_source`), `8615fc6d`에서 적용 뒤 악화·시간 초과면 검증 전 원복하고 미복구로 종료(`healing/test_w49_w50_step2_execution` `test_pg_redis_r2_rollback_before_validation_*`). 관리자 화면 타임라인 대조 남음 |
| TC-30 | 보조 혼잡 500 → 감지·분류·제한 재시도·안전 축소 | 자동 | 일부 | 자동 통과: 혼잡 공급원 실패는 오류를 남기고 캐시하지 않음, 전체 시간 초과(`crowd/test_seoul_crowd` `test_P2_*`). 감지→분류→안전 축소의 Healing 연결은 남음 |
| TC-31 | 보조 혼잡 200 stale → 현재 혼잡처럼 표시하지 않음 | 자동 | 일부 | 자동 통과: 성공 캐시 60초 만료 뒤 재확인(`test_P4_success_cache_expires_*`), 날씨 stale 표시. 혼잡 stale을 현재처럼 보이지 않는지 화면 남음 |
| TC-32 | 복구 후보 모두 부적합 → 혼잡 확인 불가, 지도·검색 정상 | 자동 + 화면 | 일부 | 자동 통과: 혼잡 미지원·날씨 오류·공지 DB 오류여도 검색·귀가 유지(`test_I13_*`). 지도·검색 화면 남음 |
| TC-33 | 검증된 대체 소스로만 전환 | - | 미시험 | 대체 공급원 없음, 해당 없음 제안(R06 확인 필요) |
| TC-34 | 정상 공급원 복귀 때 흔들림 방지 | - | 미시험 | TC-33과 같음 |
| TC-37 | LLM·에이전트 시간 초과 → 규칙(B1) 유지, 무한 재시도 0 | 자동 | 통과 | 자동: 진단 시간 초과는 규칙 판단으로 한 번만 넘김, 규칙도 시간 초과면 더 시도하지 않음(`agents/test_healing_b1_fallback`), 챗봇 실패에도 검색·귀가 정상(`test_I12_assistant_fails_*`) |
| TC-38 | 권한 없는 시뮬레이터 접근 거부·감사 기록 | 자동 | 통과 | 자동(DB): 옛 실험실 목록·상세·시작은 관리자만(`test_legacy_lab_requires_admin_for_list_detail_and_start`), W54 가드레일 시험 통과 |
| DEMO-TC-01 | 검증된 집계 지역 혼잡 정상 표시, 미매핑 미지원 | 자동 + 화면 | 미시험 | |
| DEMO-TC-02 | 모의 500 → 진단 사실·가설 → 복구 후보·기각 근거 → 실행·검증 기록 | 자동 | 미시험 | |
| DEMO-TC-03 | 500 뒤 재조회가 유효할 때만 정상 복구 | 자동 | 미시험 | |
| DEMO-TC-04 | 유효 후보 없음 → 혼잡만 확인 불가, 성공률·축소율 구분 | 자동 | 미시험 | |
| DEMO-TC-05 | 같은 장애에서 B1·A1 비교 | 재사용 | 미시험 | W51 귀가 B0·B1·A1 기록 범위 확인 필요 |
| DEMO-TC-06 | 진단·복구 판단 시간 초과·형식 오류 → B1·안전 축소로 종료 | 자동 | 통과 | 자동: 진단·복구 모델 실패·형식 오류 때 검증된 규칙으로만 복구, 규칙 시간 초과 뒤 추가 시도 없음(`agents/test_healing_b1_fallback`) |
| DEMO-TC-07 | 검증 안 된 지역 매핑은 행사 주변 혼잡으로 표시하지 않음 | 자동 + 화면 | 미시험 | |
| DEMO-TC-08 | 유효 캐시 → `valid_cache`, 화면 "유효 캐시 사용" | 자동 | 미시험 | |
| DEMO-TC-09 | 검증된 독립 공급원일 때만 `alternate_source` | - | 미시험 | 대체 공급원 없음, 해당 없음 제안 |
| DEMO-TC-10 | HTTP 200 + 본문 오류 코드를 성공으로 오판하지 않음 | 자동 | 일부 | 자동: 서울 혼잡 본문 오류 코드 처리(`crowd/test_seoul_crowd`). 코드별(ERROR-500·INFO-100·INFO-200) 분류 대조 남음 |
| DEMO-TC-11 | 갱신 지연 사전 예측과 사후 적중 측정 | - | 미시험 | 사전 예측 기능 없음, 해당 없음 제안 |
| DEMO-TC-12 | 재시도→캐시→대체 평가 뒤 최종 결과 5종 중 정확히 하나 | 자동 | 미시험 | |

④는 HEAL-TC-01~08(8), TC-30~34·37·38(7), DEMO-TC-01~12(12)로 27개입니다.

### ⑤ 장애 격리

| 시험 | 확인할 것 | 확인 방법 | 결과 | 비고 |
|---|---|---|---|---|
| AT-01 | 공개 표시·수동 관리·AI 공지 승인 중 적용 대상별 판정 | 자동 + 화면 | 미시험 | 권한 케이스는 W71 |
| AT-03 | LLM 오류 주입 중 지도·상세·관심 목록 정상, A06 호출이 1분간 더 늘지 않음 | 자동 + 화면 | 일부 | 자동 통과: 챗봇 실패에도 검색·귀가 정상(`test_I12_assistant_fails_but_search_and_return_still_work`). 1분 동안 A06 호출이 더 늘지 않는지와 관심 목록 화면 남음 |

8.3절 격리 판정(귀가 부하 중 지도·검색·상세 p95·오류율)은 시험 ID가 없는 판정 기준이라 개수에 넣지 않습니다. AT-15·RETURN-TC-11과 함께 W70에서 W106 측정기로 잽니다.

## 3. 자동 시험 실행 기록

12/21 오후, main `60886564`(①②)와 `8615fc6d`(③), 모의 공급원·모의 판단, 실제 공급원·모델 호출 0. 요약은 `runs/r1_60886564/summary.json`.

| 실행 | 조건 | 결과 |
|---|---|---|
| ① 백엔드 전체, DB 없이 | DB 시험은 건너뜀 | 2,042 통과 · 2 실패 · 304 건너뜀 |
| ② 백엔드 전체, 새 일회용 DB | PostgreSQL 17(pgvector) tmpfs 컨테이너, 마이그레이션 001~040을 새로 적용, 시험 1회만 실행 | **2,307 통과 · 11 실패 · 30 건너뜀** |
| ③ ②와 같은 방법, main `8615fc6d` | Auto-Healing 통합 뒤. Healing·SEC-05·SEC-08 시험이 새로 들어옴 | **2,398 통과 · 11 실패 · 30 건너뜀.** 실패 11건은 ②와 같은 시험(새 실패 0, 고쳐진 것 0). Healing·SEC-05·SEC-08 시험 91건 모두 통과 |

- ②에서 건너뛴 30건: 실제 DB 컨테이너 재시작·로그 읽기·실제 값 대조처럼 따로 켜야 하는 시험 26건, 서울 혼잡 실호출 3건, 일회용 Redis 1건. W69 판정에 쓴 시험은 없습니다.
- 실패 11건은 모두 W69 대상 기능의 결함이 아니라 시험 쪽 문제로 보았고, 아래 4절에 따로 적었습니다(W69-D01~D04).
- **같은 DB를 두 번 쓰면** `api/test_healing_postgres`가 9건 실패합니다(앞 실행이 남긴 사건·지표 행 때문에 "이미 다른 사건에 연결된 지표"). 새 빈 DB에서는 98건 모두 통과합니다. 그래서 ②는 새 DB로 한 번만 돌렸습니다. Healing DB 시험은 실행마다 새 DB가 필요합니다.

**다시 돌리는 법 (②)**

1. 빈 PostgreSQL 17(pgvector) 컨테이너를 새로 띄웁니다. 예: `docker run -d --name w69-testdb --tmpfs /var/lib/postgresql/data -e POSTGRES_PASSWORD=<임의값> -e POSTGRES_DB=noldaga -p 127.0.0.1:15436:5432 pgvector/pgvector:pg17`
2. 마이그레이션을 적용합니다: `DB_MIGRATION_DSN=postgresql://postgres:<임의값>@127.0.0.1:15436/noldaga python -m backend.shared.db.migrate`(001~040)
3. 마이그레이션이 만든 `noldaga_app`·`noldaga_service` 역할에 임의 비밀번호를 줍니다(`ALTER ROLE ... PASSWORD`).
4. `TEST_DB_URL`(service 역할)·`TEST_DB_APP_URL`(app 역할)·`TEST_DB_MIGRATION_URL`(postgres)을 그 DB로 맞추고, AGENTS.md 8절의 pytest 명령으로 `backend/tests` 전체를 한 번만 돌립니다.
5. 끝나면 컨테이너를 지웁니다(`docker rm -f w69-testdb`). 비밀번호는 저장소에 남기지 않습니다.

## 4. 결함

| 결함 ID | 시험 | 증상 | 막음 | 담당 | 발견일 | 인계일 | 수정 커밋 | 재시험 |
|---|---|---|---|---|---|---|---|---|
| W69-D01 | (W69 대상 밖, 귀가 A04·A06) | `api/test_assistant_route_postgres` 9건 중 8건 실패: 귀가 결과가 `unavailable`(`ROUTE_UPSTREAM_ERROR`). 원인: 경로 조회 뒤 결과를 Redis에 남기는 `record_sync_result`(yejin `6a90f811`, 12/17)가 시험용 가짜 Redis(`with` 문·`eval` 없음)에서 TypeError를 내고, 기록 함수가 Redis·OS·값 오류만 잡아 귀가 결과까지 실패로 바뀜. 이분 탐색으로 `6a90f811`부터 실패 확인(12/17 main `5619b8a6`은 9건 통과). 실제 Redis에서는 재현 안 됨 | 아니오 | R03(시험)·R01(`api_call_status.py`) | 12/21 | 미정 | | |
| W69-D02 | (W69 대상 밖, A2) | `api/test_a2_agent_local::test_baseline_from_real_db_reaches_diagnosis`: 진단 입력 `baseline_30s`에 `complete` 키가 없음(KeyError). 12/17 main `5619b8a6`에서도 같은 실패 | 아니오 | R06(시험 작성) | 12/21 | 미정 | | |
| W69-D03 | (공통) | `api/test_step1_common::test_R5_no_external_calls`: 모의 API 안 네트워크 호출 2곳. `healing/executor.py`는 프로세스 안 `MockTransport`라 외부로 안 나감(감시 시험 허용 목록에 이 방식이 없음). `services/meeting_place_keyword.py`는 `ASSISTANT_PROVIDER`가 openai·db이고 키가 있을 때만 OpenAI를 부르는데 실제 공급원 목록에 없음. 둘 다 yejin 12/18 커밋 | 아니오 | R03(감시 시험)·R01 | 12/21 | 미정 | | |
| W69-D04 | (W128) | `api/test_notify::test_chat_report_scope_audit_and_moderation`: 신고 상세 응답에 `moderation` 칸이 추가돼 기대값과 다름. 12/18부터 알려진 차이 | 아니오 | R06 | 12/18 | 미정 | | |

## 5. 정할 것

- **결함 D01의 고칠 곳:** 시험의 가짜 Redis에 `eval`·`with`를 더하는 것과 별개로, 상태 기록 실패가 귀가 결과를 바꾸지 않게 `record_sync_result`가 모든 예외를 삼키도록 할지 R01·R03이 정해야 합니다(실제 Redis 장애 종류가 늘면 같은 일이 생길 수 있음).

- **실제 호출:** TourAPI·서울시·기상청은 무료지만 하루 사용량이 있습니다. TMAP(DATA-TC-01 가는 길)은 팀 공지 뒤에만 씁니다. 키는 사용자가 직접 넣습니다.
- **해당 없음 후보:** TC-33·34, DEMO-TC-09(검증된 대체 공급원 없음), DEMO-TC-11(사전 예측 기능 없음). 수용 설계서 문구가 바뀌는 일이라 R06 확인 뒤 확정합니다.
