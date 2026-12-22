# W69 데이터 미지원·지연·오류·Auto-Healing 상태 검증 결과

**이 문서는** WBS W69(R04 한태경 / R03 권오현, 12/21–12/23)의 시험 결과표입니다. 수용 테스트 설계서 7.4절이 W69에 배정한 시험 57개를 다섯 묶음으로 나눠, 시험마다 무엇으로 확인했는지와 결과를 적습니다.

- **먼저 볼 곳:** 1절 한눈 표 → 결과가 "실패·차단"인 행 → 4절 결함
- **시험 정의:** [수용 테스트 설계서](../../놀다가_수용_테스트_설계서.md) 3·6·7·8.3절, TC·DEMO-TC·DATA-TC 원래 정의는 [요구사항 시험 상세](../../../Step%201/놀다가_요구사항_시험_상세.md)
- **원자료:** 이 폴더 `runs/r1_60886564`·`runs/r2_8615fc6d`(자동 시험 통과 수와 실패한 시험 이름), `runs/r3_screen_8615fc6d`(화면 캡처·화면 글·시험 스크립트), `runs/r4_demo02_43b2d4db`(12/22 DEMO-TC-02 재시험), `runs/r5_ohyun_bdf0d414`(12/22 D01~D04 재시험), `runs/r6_d06d07_yejin_281d434a`(12/22 D06·D07 재시험), `runs/r7_d05_yubeen_071fb346`(12/22 D05 재시험, 관리자 격리 시험 4종), `runs/r9_crowd_071fb346`(12/22 혼잡 원본 장애 B1~B5, 대조 `a91ec249/`), `runs/r11_main_c80e4b06`(12/22 main `c80e4b06` D01·D02·D04 DB 재시험), `runs/r12_data_c80e4b06`(12/22 DATA-TC-04 소개·입장료·시설 원본 대조), `runs/r13_crowd_real`(12/22 TC-10·11·DATA-TC-06 실호출 화면·API), `runs/r15_at01`(12/22 AT-01 공지). 실호출 기록은 12/22~23 실행 뒤 `runs/`에 더합니다

| 항목 | 값 |
|---|---|
| 기준 커밋 | main `8615fc6d`(12/21 15:33, Auto-Healing 통합). 1차 자동 시험은 `60886564`에서 했고, `8615fc6d`에서 다시 돌려 같은 결과를 확인함(3절). 바뀌면 행마다 적음 |
| 기본 조건 | 모의 공급원·모의 판단. 실제 공급원 호출은 따로 표시(`실호출`) |
| 시험 DB | 자동 시험: 일회용 PostgreSQL 17(pgvector), 마이그레이션 040. 화면 시험: W128 시험 묶음(`nolw128`, 축제 879건 적재 DB, 마이그레이션 040)을 `8615fc6d`로 다시 빌드 |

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
| ② 축제 정보 화면 | 13 | 6 | 4 | 2 |  |  | 1 |
| ③ 데이터 범위 | 7 | 1 | 5 |  |  |  | 1 |
| ④ Auto-Healing 상태 | 27 | 12 | 8 | 2 |  | 2 | 3 |
| ⑤ 장애 격리 | 2 |  | 2 |  |  |  |  |
| 합계 | 57 | 19 | 27 | 4 | 0 | 2 | 5 |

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
| TC-06 | 지도 마커·목록 카드 같은 축제 집합, 좌표 없는 축제는 목록에만 | 화면 | 일부 | 화면(`8615fc6d`, 모의, `runs/r3_screen_8615fc6d`): 홈 카드 8개·전체 목록 카드 표시. 전국 여러 축제 마커를 한 지도에 띄우는 화면은 없음(지도 탭은 선택한 축제 1곳 마커). 좌표 없는 승인 축제가 DB에 0건이라 "목록에만" 확인 불가. 기획 확인 남음 |
| TC-07 | 지역 검색·필터 | 화면 | 통과 | 화면(`8615fc6d`, 모의, `runs/r3_screen_8615fc6d`): 지역 "부산" 선택 → 카드 5개 모두 부산, DB(승인·종료 전 부산) 5건과 같음. `TC-07_busan` |
| TC-08 | 진행·예정·종료 기간 필터 | 화면 | 통과 | 화면(`8615fc6d`, 모의, `runs/r3_screen_8615fc6d`): 진행 중 30·예정 15 카드가 DB 기간과 모두 맞음. 종료는 "더 보기" 나눔 표시, 불러온 320건 중 기간 틀림 0. `TC-08_*` |
| TC-09 | 카드·마커 선택 → 같은 ID 상세·공식 링크 | 화면 | 통과 | 화면(`8615fc6d`, 모의, `runs/r3_screen_8615fc6d`): 목록 카드 → 같은 ID 상세(`/festivals/<ID>`), 제목·공식 홈페이지 링크가 DB와 같음. 마커 선택은 지도 탭 1곳이라 같은 상세로 이어짐. `TC-09_detail` |
| TC-10 | 서울 혼잡 단계·기준 시각·추정 인구 | 실호출 + 화면 | 실패 | 12/22 main `c80e4b06`, 서울 실시간 도시데이터 실호출(`runs/r13_crowd_real`). 서울빛초롱축제·청계천의 빛 상세 화면에 주변 5개 지역 단계("보통", 노랑)와 추정 인구(예: 광화문·덕수궁 42,000~44,000명)가 나옴. **혼잡 기준 시각은 화면에 없음**(W69-D10): API에는 `observed_at`(12:20)과 "기준 12:20 KST" 안내가 있으나 혼잡 카드가 쓰지 않음. 같은 묶음의 날씨 카드는 관측 시각을 보여 줌. 현장 모드는 "주변 혼잡: 보통" 한 줄 |
| TC-11 | 현재와 12시간 전망 구분 | 실호출 + 화면 | 실패 | 12/22 main `c80e4b06` 실호출(`runs/r13_crowd_real`): 응답의 전망 `forecast`가 빈 목록. 서버(`services/seoul_crowd.py:247`)가 원본 전망을 받지 않고 `forecast=[]`로 고정함. 화면에도 전망 없음(12/21 모의 시험에서도 응답에 전망을 넣어도 표시 안 됨, `runs/r3_screen_8615fc6d`). 전망을 제공할지부터 기획 확인 필요(W69-D11) |
| TC-12 | 서울 밖·미매핑 축제는 상세 유지, "혼잡도 미지원" | 화면 | 통과 | 자동 통과: 서울 밖·미매핑은 공급원 호출 없이 `unsupported`(`crowd/test_seoul_crowd` `test_P1_unsupported_*`), 혼잡 미지원이어도 귀가 유지(`integration/test_screen_degraded_flows` `test_I13_crowd_unsupported_*`). 화면(`8615fc6d`, 모의, `runs/r3_screen_8615fc6d`): 부산·서울 미매핑 축제 모두 상세·날씨·주변 정보 유지, 혼잡 칸만 "이 지역은 아직 지원하지 않아요". 서울 미매핑에도 같은 문구라 W69-D06 |
| TC-13 | 혼잡 "높음"이어도 위험·통제 확정 문구 0 | 자동 + 화면 | 통과 | 화면(`8615fc6d`, 모의, `runs/r3_screen_8615fc6d`), 혼잡 응답을 가로채 "붐빔" 구역을 넣음: 축제 상세·지도 모두 단계만 표시, 위험·통제·대피·확정 문구 0. `TC-13_detail`, `MAP_crowd_ok` |
| TC-14 | 평소 대비 원본 필드가 없으면 비교 지표 만들지 않음 | 자동 | 통과 | 화면(`8615fc6d`, 모의, `runs/r3_screen_8615fc6d`): 평소 대비 원본 필드가 없는 응답에서 "평소 대비" 같은 비교 지표 0(상세·지도) |
| TC-15 | 날씨 출처·발표·예보 시각 구분, 지연 값을 최신으로 표시 0 | 실호출 + 자동 | 일부 | 자동 통과: 격자 변환·캐시, 지연·일부 예보 실패, 키 비노출(`festival_info/test_festival_info` `test_weather_*`), 날씨 오류여도 귀가 유지(`test_I13_weather_*`). 실제 기상청 호출·화면 남음 |
| TC-16 | 시설 7종 카테고리, 병원 출처, 보관함·약국 보류 | 자동 + 화면 | 일부 | 자동 통과: 시설 카테고리·거리 제한·미지원, 검증 전 `unverified`, 병원 대체 조회(`festival_info/test_facilities`). 화면은 이 시험 묶음에서 시설 위치 DB 조회가 꺼져 있어(모든 종류 `unverified` 0건) 확인 불가 |
| TC-17 | 식당·카페·편의점 주변 검색, 출처 | 실호출 + 화면 | 미시험 | |
| TC-18 | 통제·무정차 공지 구간·시간·출처, 미확인 시 확정 문구 0 | 자동 + 화면 | 일부 | 자동 통과: 공지 유효 기간 경계·출처·검토 필요(`api/test_notices`), 공지 DB 오류여도 귀가 유지(`test_I13_notice_db_*`). 화면 문구 남음 |

### ③ 데이터 범위

| 시험 | 확인할 것 | 확인 방법 | 결과 | 비고 |
|---|---|---|---|---|
| DATA-TC-01 | 전국 축제·가는 길·날씨·버스·돌발·방문 예측 지역 범위 | 실호출 | 미시험 | 가는 길은 TMAP(팀 하루 10회), 팀 공지 뒤 |
| DATA-TC-02 | 서울 전용 자료는 서울만, 미매핑 `unsupported`, 검증 전 `unverified` | 자동 + 화면 | 일부 | 자동 통과: 서울 혼잡 미매핑 `unsupported`, 시설 `unverified`·서울 메타데이터 유지. 화면 남음 |
| DATA-TC-03 | 서울 밖 축제는 전국 공통 자료 유지, 서울 전용 자료 `unsupported` | 화면 | 통과 | 화면(`8615fc6d`, 모의, `runs/r3_screen_8615fc6d`): 부산 축제 상세에서 날씨·교통 공지·주변 정보 칸 유지, 서울 전용인 혼잡만 "이 지역은 아직 지원하지 않아요"(API `unsupported`, `coverage.supported=false`). `TC-12_busan` |
| DATA-TC-04 | 소개·입장료·시설은 실제 원본·좌표만 | 자동 + 화면 | 일부 | 12/22 main `c80e4b06`, API만(외부 호출 0회, `runs/r12_data_c80e4b06`). 소개·입장료 32/32가 DB 원본과 같음(입장료 없는 축제는 879개 중 2개뿐, 두 곳 모두 문구를 지어내지 않음). 서울 축제 3곳의 시설 501개가 모두 DB 원본 분류·좌표 그대로, 반경 1km 안. 자전거 존은 따로 `ok`, 택시 승강장은 DB 자료 0건이라 `unverified`(지어낸 항목 없음), 물품보관함·약국 `unsupported`. 서울 밖 축제 2곳은 0건 `unverified`(카카오 보충 조회는 끔). **화면 미확인**: 카카오 지도 키가 `localhost:3000`에만 등록돼 시험 묶음 주소에서 지도가 뜨지 않음 |
| DATA-TC-05 | 귀가 경로 `area_evidence`·`mode_evidence` 구분 | 자동 | 일부 | 자동 통과: 귀가 경로 `area_evidence`·`mode_evidence`(`routes/test_bus_crowding*`, `api/test_step2_routes`). 실제 경로 남음 |
| DATA-TC-06 | 방문 집중 예측과 현재 혼잡 라벨·색·시간 분리 | 화면 | 일부 | 12/22 main `c80e4b06`, TourAPI·서울 도시데이터 실호출(`runs/r13_crowd_real`). 방문 예측 API는 정상(청계광장 7일 비율 90.07%·80.98%…, 지역 수요 "중구 타권역 방문자 비중")이고 혼잡 응답과 칸·단위·시간이 따로 있음. 그러나 **사용자 화면 어디서도 방문 예측 API를 부르지 않음**(관리자 연동 현황만) → 화면 분리는 판정 불가(W69-D11) |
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
| HEAL-TC-08 | 감지→진단→예약→적용→재검증(→원복) 타임라인, 관리자 화면 일치 | 자동(DB) + 화면 | 일부 | 자동(DB): A-2 감지→진단→예약 전체(`test_a2_end_to_end`), 원복 인계(`test_rollback_handoff_and_trusted_agent_source`), `8615fc6d`에서 적용 뒤 악화·시간 초과면 검증 전 원복하고 미복구로 종료(`healing/test_w49_w50_step2_execution` `test_pg_redis_r2_rollback_before_validation_*`). 관리자 화면 타임라인 대조 남음. 화면: `8615fc6d` 격리 시험 타임라인은 감지·진단 저장 뒤 미해결로 끝나 예약·적용 단계가 화면에 안 나옴(W69-D05), `a91ec249`에서는 감지→진단→선택→적용→해제→재검증 순서로 표시. 12/22 yubeen `071fb346`에서도 B-1·B-2·C-1·C-2 네 시나리오 모두 이 순서로 6/6단계 표시(`runs/r7_d05_yubeen_071fb346`). 자동 기록과 화면 시각 하나하나 대조는 남음 |
| TC-30 | 보조 혼잡 500 → 감지·분류·제한 재시도·안전 축소 | 자동 | 일부 | 자동 통과: 혼잡 공급원 실패는 오류를 남기고 캐시하지 않음, 전체 시간 초과(`crowd/test_seoul_crowd` `test_P2_*`). 감지→분류→안전 축소의 Healing 연결은 남음 |
| TC-31 | 보조 혼잡 200 stale → 현재 혼잡처럼 표시하지 않음 | 자동 | 일부 | 자동 통과: 성공 캐시 60초 만료 뒤 재확인(`test_P4_success_cache_expires_*`), 날씨 stale 표시. 혼잡 stale을 현재처럼 보이지 않는지 화면 남음 |
| TC-32 | 복구 후보 모두 부적합 → 혼잡 확인 불가, 지도·검색 정상 | 자동 + 화면 | 일부 | 자동 통과: 혼잡 미지원·날씨 오류·공지 DB 오류여도 검색·귀가 유지(`test_I13_*`). 지도·검색 화면 남음 |
| TC-33 | 검증된 대체 소스로만 전환 | - | 해당 없음 | 검증된 대체 혼잡 공급원이 없어 전환할 대상이 없음. R06 12/22 승인: 사유를 적고 해당 없음 처리. 대체 공급원이 생기면 다시 시험 |
| TC-34 | 정상 공급원 복귀 때 흔들림 방지 | - | 해당 없음 | TC-33과 같은 사유(대체 공급원이 없어 "복귀" 전환도 없음). R06 12/22 승인 |
| TC-37 | LLM·에이전트 시간 초과 → 규칙(B1) 유지, 무한 재시도 0 | 자동 | 통과 | 자동: 진단 시간 초과는 규칙 판단으로 한 번만 넘김, 규칙도 시간 초과면 더 시도하지 않음(`agents/test_healing_b1_fallback`), 챗봇 실패에도 검색·귀가 정상(`test_I12_assistant_fails_*`) |
| TC-38 | 권한 없는 시뮬레이터 접근 거부·감사 기록 | 자동 | 통과 | 자동(DB): 옛 실험실 목록·상세·시작은 관리자만(`test_legacy_lab_requires_admin_for_list_detail_and_start`), W54 가드레일 시험 통과 |
| DEMO-TC-01 | 검증된 집계 지역 혼잡 정상 표시, 미매핑 미지원 | 자동 + 화면 | 일부 | 화면(`8615fc6d`, 모의, `runs/r3_screen_8615fc6d`): 미매핑은 미지원 확인. 가로채기 응답으로 지도 탭은 단계·추정 인구·"서울시 관측 시각"·지연 시 "업데이트 지연"·원본 오류 시 "확인할 수 없어요" 표시. 축제 상세 혼잡 카드에는 관측 시각·출처가 없음(W69-D07). 12/22 D07 재시험(yejin `281d434a`, `runs/r6_d06d07_yejin_281d434a`): 상세 카드에도 "관측 시각"·"출처 서울시 실시간 도시데이터"(모의면 "모의 데이터") 표시, main 병합 대기. 검증된 실제 집계 지역은 실호출 남음 |
| DEMO-TC-02 | 모의 500 → 진단 사실·가설 → 복구 후보·기각 근거 → 실행·검증 기록 | 자동 | 통과 | **12/22 D05 수정 재시험 통과**(main `0c195a30` + yubeen `071fb346`, 12/22 11:42 main `71129fdb`에 들어감, `runs/r7_d05_yubeen_071fb346`): 같은 조작(B-2, 120초, 조짐 후 장애 발생, 규칙 판단)에서 장애 조짐 감지→장애 감지→진단 저장("격리 공급원 실패가 반복됐습니다")→R6 서비스 기능 축소 선택→복구 적용→조치 해제·재검증, 6/6단계·제한 운영, 감지부터 검증 종료까지 40초(사건 목록 39초), `recovery_hold` 없음. 이전 기록: 12/22 재시험(main `43b2d4db`, `runs/r4_demo02_43b2d4db`): 같은 조작에서 그대로 3/6단계 미해결(`recovery_hold=model_deferred`, 사건 `crowd_upstream`, `final_mode=unresolved`). `43b2d4db`는 귀가(`internal_route`) 보류 사건 종료만 고쳐 이 시험에는 해당 없음. 첫 시험: 화면(`8615fc6d`, 모의, `runs/r3_screen_8615fc6d`), 관리자 격리 시험 "B-2 혼잡 정보 API 일부 장애"(규칙 판단, 모의 공급원, 120초, 조짐 후 장애 발생): 감지→진단 저장까지 되고 Recovery가 제안을 보류(`model_deferred`)해 조치 없이 "실행 오류로 장애 해제", 최종 미해결. 같은 조작을 이전 main `a91ec249` 백엔드로 하면 R6 기능 축소 선택→적용→재검증, 6/6단계·제한 운영(40초). W69-D05 |
| DEMO-TC-03 | 500 뒤 재조회가 유효할 때만 정상 복구 | 자동 | 실패 | 12/22 관리자 격리 시험 API(main `0c195a30` + yubeen `071fb346`, 규칙 판단, 120초, 조짐 후, `runs/r9_crowd_071fb346`): B2(500 한 번 뒤 재조회 정상)가 복구 제안 보류(`model_deferred`)로 복구 계획 없이 `final_mode=unresolved`. 같은 조작을 정책 전환 전 `a91ec249` 백엔드로 하면 `bounded_retry` → 개선 → `normal_recovered`. 반대 경우 B5(200이지만 관측 75분 전)도 `unresolved`라 정상 복구로 잘못 기록되지는 않지만, 모든 경우가 미해결이라 검증 근거가 안 됨. W69-D08 |
| DEMO-TC-04 | 유효 후보 없음 → 혼잡만 확인 불가, 성공률·축소율 구분 | 자동 | 일부 | 화면(`8615fc6d`, 모의, `runs/r3_screen_8615fc6d`): 혼잡 원본 오류(가로채기)일 때 지도 혼잡 칸만 "확인할 수 없어요", 축제 목록·상세·지도는 정상. 성공률·축소율 구분 기록은 W69-D05 수정 뒤 격리 시험으로. 12/22 B-2 격리 시험(`071fb346`) 결과 화면은 p95·유효 응답률·모의 공급원 호출 수 전후만 보여 주고 성공률과 축소율을 따로 나누지 않음 — 남음. 12/22 R06: 지표 제공 여부를 확인한 뒤 R01과 화면 보완 예정 |
| DEMO-TC-05 | 같은 장애에서 B1·A1 비교 | 재사용 | 미시험 | W51 귀가 B0·B1·A1 기록 범위 확인 필요 |
| DEMO-TC-06 | 진단·복구 판단 시간 초과·형식 오류 → B1·안전 축소로 종료 | 자동 | 통과 | 자동: 진단·복구 모델 실패·형식 오류 때 검증된 규칙으로만 복구, 규칙 시간 초과 뒤 추가 시도 없음(`agents/test_healing_b1_fallback`) |
| DEMO-TC-07 | 검증 안 된 지역 매핑은 행사 주변 혼잡으로 표시하지 않음 | 자동 + 화면 | 통과 | 화면(`8615fc6d`, 모의, `runs/r3_screen_8615fc6d`): 혼잡 구역 연결이 없는 서울 축제(숭례문 파수의식)는 혼잡 단계를 보이지 않고 미지원으로 표시(API `unsupported`, 구역 0). 문구는 W69-D06 |
| DEMO-TC-08 | 유효 캐시 → `valid_cache`, 화면 "유효 캐시 사용" | 자동 | 실패 | 12/22 같은 방법(`runs/r9_crowd_071fb346`): B1(원본 연결 실패)·B3(시간 초과)이 `model_deferred` → `unresolved`, 화면 데이터 상태 `unavailable`. `a91ec249`에서 B1은 `valid_cache_serve` → 개선 → `valid_cache`(화면 데이터 상태도 `valid_cache`). 화면 "유효 캐시 사용" 문구는 수정 뒤 확인. W69-D08 |
| DEMO-TC-09 | 검증된 독립 공급원일 때만 `alternate_source` | - | 미시험 | 대체 공급원 없음, 해당 없음 제안 |
| DEMO-TC-10 | HTTP 200 + 본문 오류 코드를 성공으로 오판하지 않음 | 자동 | 일부 | 자동: 서울 혼잡 본문 오류 코드 처리(`crowd/test_seoul_crowd`). 코드별(ERROR-500·INFO-100·INFO-200) 분류 대조 남음 |
| DEMO-TC-11 | 갱신 지연 사전 예측과 사후 적중 측정 | - | 미시험 | 사전 예측 기능 없음, 해당 없음 제안 |
| DEMO-TC-12 | 재시도→캐시→대체 평가 뒤 최종 결과 5종 중 정확히 하나 | 자동 | 일부 | 12/22(`runs/r9_crowd_071fb346`): 사건 7개(지금 코드 B1~B5, `a91ec249` B1·B2) 모두 `incident_outcomes` 결과가 정확히 1행이고 화면 데이터 상태(`ui_data_mode`)와 일치. 재시도→캐시→대체 순서 평가는 지금 코드에서 복구 시도가 하나도 없어 확인 못 함(W69-D08). B4(429)도 `unresolved` |

④는 HEAL-TC-01~08(8), TC-30~34·37·38(7), DEMO-TC-01~12(12)로 27개입니다.

### ⑤ 장애 격리

| 시험 | 확인할 것 | 확인 방법 | 결과 | 비고 |
|---|---|---|---|---|
| AT-01 | 공개 표시·수동 관리·AI 공지 승인 중 적용 대상별 판정 | 자동 + 화면 | 일부 | 12/22 main `c80e4b06`, 외부 호출 0회(`runs/r15_at01`). 자동 `test_notices`·`test_notice_db` 29 통과(새 DB 001~041). 시험 묶음 API 24/24 통과: **수동 관리** 운영자 등록 201 `pending`·수정 200·승인된 공지 재수정 시 `pending` 전환과 공개 제외·일반 회원 등록·수정·승인 403·`notice_events` 5행(작성자·변경 전후 값·시각). **공개 표시(API)** 원문·출처·게시/효력 시각 있음, 효력 종료·다른 축제 공지 섞임 0, 운영 공지와 교통 통제 유형 구분. **승인 흐름** 승인 대기·반려 통제 공지는 경로에 반영 0, 승인 뒤 통제 버전 갱신·같은 경로 재요청 `ROUTE_CONTROL_CHANGED`·새 요청에 통제 안내, 반려 사유 이력. AI 공지 구조화(FR-D04)는 서버에 없어 같은 승인 흐름을 수동 통제 공지로 확인. **화면**: 공지 카드에 유형·제목·본문·적용 기간은 보이나 출처·원문 게시 시각이 없음(W69-D12). 시험 공지 6개는 끝난 뒤 종료 처리. 권한 세부 케이스는 W71 |
| AT-03 | LLM 오류 주입 중 지도·상세·관심 목록 정상, A06 호출이 1분간 더 늘지 않음 | 자동 + 화면 | 일부 | 자동 통과: 챗봇 실패에도 검색·귀가 정상(`test_I12_assistant_fails_but_search_and_return_still_work`). 1분 동안 A06 호출이 더 늘지 않는지와 관심 목록 화면 남음 |

8.3절 격리 판정(귀가 부하 중 지도·검색·상세 p95·오류율)은 시험 ID가 없는 판정 기준이라 개수에 넣지 않습니다. AT-15·RETURN-TC-11과 함께 W70에서 W106 측정기로 잽니다.

## 3. 자동 시험 실행 기록

12/21 오후, main `60886564`(①②)와 `8615fc6d`(③), 모의 공급원·모의 판단, 실제 공급원·모델 호출 0. 요약은 `runs/r1_60886564/summary.json`.

| 실행 | 조건 | 결과 |
|---|---|---|
| ① 백엔드 전체, DB 없이 | DB 시험은 건너뜀 | 2,042 통과 · 2 실패 · 304 건너뜀 |
| ② 백엔드 전체, 새 일회용 DB | PostgreSQL 17(pgvector) tmpfs 컨테이너, 마이그레이션 001~040을 새로 적용, 시험 1회만 실행 | **2,307 통과 · 11 실패 · 30 건너뜀** |
| ③ ②와 같은 방법, main `8615fc6d` | Auto-Healing 통합 뒤. Healing·SEC-05·SEC-08 시험이 새로 들어옴 | **2,398 통과 · 11 실패 · 30 건너뜀.** 실패 11건은 ②와 같은 시험(새 실패 0, 고쳐진 것 0). Healing·SEC-05·SEC-08 시험 91건 모두 통과 |
| ④ 12/22 D01~D04 재시험, `origin/ohyun bdf0d414`(main 미병합) | ②와 같은 방법, 마이그레이션 001~041. D02 시험 파일 `test_a2_agent_local.py`만 dayoung `5f004a42` 판으로 바꿔 얹음. 요약 `runs/r5_ohyun_bdf0d414/summary.json` | 대상 4파일 52 통과. **전체 2,633 통과 · 0 실패 · 30 건너뜀**(건너뜀은 ③과 같은 따로 켜는 시험). ③의 실패 11건 모두 통과 |
| ⑤ 12/22 main `c80e4b06` D01·D02·D04 재시험 | ②와 같은 방법(새 일회용 PostgreSQL 17, 마이그레이션 001~041), 대상 시험 파일만. 스크립트 `runs/r11_main_c80e4b06/w69_partrun_main.sh` | D04 1 통과. D01 7 실패·2 통과(W69-D09). D02 1 실패·4 통과(수정 커밋 main 밖). 같은 main의 DB 없는 백엔드 전체는 2,758 통과·45 실패(귀가 경로 병합에서 생김, `Docs/Step 4/evidence/b14_rag_excerpt/main_c80e4b06_failed.txt`) |

- ②에서 건너뛴 30건: 실제 DB 컨테이너 재시작·로그 읽기·실제 값 대조처럼 따로 켜야 하는 시험 26건, 서울 혼잡 실호출 3건, 일회용 Redis 1건. W69 판정에 쓴 시험은 없습니다.
- 실패 11건은 모두 W69 대상 기능의 결함이 아니라 시험 쪽 문제로 보았고, 아래 4절에 따로 적었습니다(W69-D01~D04). 화면 시험에서 찾은 결함은 W69-D05~D07, 관리자 격리 시험 API에서 찾은 결함은 W69-D08, main `c80e4b06` DB 재시험에서 찾은 결함은 W69-D09, 실호출 화면 시험에서 찾은 결함은 W69-D10·D11, AT-01에서 찾은 결함은 W69-D12입니다.
- **같은 DB를 두 번 쓰면** `api/test_healing_postgres`가 9건 실패합니다(앞 실행이 남긴 사건·지표 행 때문에 "이미 다른 사건에 연결된 지표"). 새 빈 DB에서는 98건 모두 통과합니다. 그래서 ②는 새 DB로 한 번만 돌렸습니다. Healing DB 시험은 실행마다 새 DB가 필요합니다.

**화면 시험 (12/21 오후, `8615fc6d`, 모의 공급원)**

| 실행 | 방법 | 결과 |
|---|---|---|
| ④ 공개 화면 | Playwright(헤드리스 크롬)로 홈·전체 목록·지도·축제 상세·현장 화면을 열어 캡처, 보이는 글과 DB 값을 대조. 혼잡이 보이는 경우는 실제 집계 지역이 없어서 `/crowd` 응답을 브라우저에서 가로채 "붐빔"·지연·원본 오류 세 가지를 넣음 | TC-07·08·09·12·13·14, DATA-TC-03, DEMO-TC-07 통과. W69-D06·D07 |
| ⑤ 관리자 격리 시험 | 관리자 로그인 → 운영 대시보드 "정상 시험 요청 시작" 20초 → 장애 유형 B-2, 최대 주입 120초, 시험 흐름 "조짐 후 장애 발생"(화면 기본값) → 장애 주입 시작. 실험 모드(`HEALING_LAB_ENABLED=true`)는 이 시험 동안만 켜고 끝난 뒤 껐음. 규칙 판단, OpenAI 키 없음 | `8615fc6d`: 3/6단계에서 미해결. 같은 조작을 API만 `a91ec249` 이미지로 바꿔 하면 6/6단계 제한 운영(40초). 12/22 main `43b2d4db`(API·스케줄러만 다시 빌드, 화면·에이전트는 코드 변경 없음)도 3/6단계 미해결, 400초 지켜봐도 그대로. **12/22 main `0c195a30` + yubeen `071fb346`(API·스케줄러만 다시 빌드)**: B-2 6/6 제한 운영 40초, B-1 6/6 대체 공급원(대체 API 전환) 40초, C-1 6/6 대체 공급원 20초, C-2 6/6 제한 운영 20초. DEMO-TC-02 통과, W69-D05 해결 |
| ⑥ 혼잡 원본 장애 (12/22) | 관리자 격리 시험 API(`POST /api/v1/admin/operations/local-recovery-trial`)로 화면 선택지에 없는 혼잡 시나리오 B2·B5·B1·B3·B4를 차례로 주입(120초, 규칙 판단, 조짐 후 장애 발생, 앞에 정상 시험 요청 20초). 끝난 뒤 사건별 `incident_outcomes`·`recovery_attempts`·`recovery_plans`·`incident_events`를 DB에서 읽어 대조. 스크립트 `w69_crowd.py`. 같은 조작을 백엔드만 `a91ec249`로 바꿔 B2·B1 대조. 실험 모드는 시험 동안만 켜고 끝난 뒤 껐고 이미지도 되돌림 | main `0c195a30` + `071fb346`: 5종 모두 `unresolved`. `a91ec249`: B2 `normal_recovered`, B1 `valid_cache`. DEMO-TC-03·08 실패, DEMO-TC-12 일부, W69-D08 |
| ⑦ 원본 대조 (12/22, main `c80e4b06`) | API를 시설 DB 조회 모드(`FACILITIES_PROVIDER=real`)로 잠시 다시 띄우고 카카오 키는 비워 외부 호출 0회. 축제 상세 API의 소개·입장료를 DB 원본과 해시로 대조(입장료 있는 30 + 없는 2), 서울 축제 3곳·서울 밖 2곳의 시설 응답을 DB `facilities` 행(분류·좌표)과 대조. 끝난 뒤 원래 설정으로 되돌림. 스크립트 `runs/r12_data_c80e4b06/w69_data04.py` | DATA-TC-04 |
| ⑧ 실호출 화면 (12/22, main `c80e4b06`) | 팀 공지 뒤 API를 서울 혼잡·방문 예측 실제 모드(`CROWD_PROVIDER=real`, `VISIT_FORECAST_PROVIDER=real`)로 잠시 다시 띄움(TMAP·OpenAI 키 없음). 혼잡 지역·방문 예측이 모두 승인된 서울빛초롱축제·청계천의 빛의 상세·현장 화면을 Playwright로 캡처하고 API 응답과 대조. 서울 도시데이터 10회·TourAPI 몇 회 호출. 끝난 뒤 원래 설정으로 되돌림, 결과 파일에 키 값 없음 확인. 스크립트 `runs/r13_crowd_real/w69_real.mjs` | TC-10·11, DATA-TC-06 |
| ⑨ 공지 (12/22, main `c80e4b06`) | 자동: ②와 같은 방법으로 `test_notices.py`·`test_notice_db.py`. API: 시험 묶음에서 운영자·관리자·일반 회원 계정으로 공지 등록·수정·승인·반려·종료와 공개 목록·모의 경로 요청을 실행, `notice_events` 조회. 화면: 축제 상세 공지 카드 캡처. 끝난 뒤 시험 공지 종료. 스크립트 `runs/r15_at01/w69_at01.py`·`w69_at01_scr.mjs` | AT-01 |

- 12/21 기록에는 시험 흐름을 "조짐 없이 장애 발생"으로 적었으나, 스크립트의 흐름 선택 클릭이 적용되지 않아 세 번(`8615fc6d`·`a91ec249`·`43b2d4db`) 모두 "조짐 후 장애 발생"(`skip_warning=false`, 10초 뒤 조짐 감지)으로 돌았습니다. 세 번의 조건은 같아 비교는 유효합니다. 12/22 정정.
- 주입 시간 30초로 한 첫 시도는 감지 전에 시간이 끝나 자동 해제돼 판정에 쓰지 않았습니다.
- 화면 시험에 쓴 계정은 W128 때 만든 시험 계정입니다(관리자 1명). 비밀번호는 저장소에 남기지 않습니다.

**다시 돌리는 법 (②)**

1. 빈 PostgreSQL 17(pgvector) 컨테이너를 새로 띄웁니다. 예: `docker run -d --name w69-testdb --tmpfs /var/lib/postgresql/data -e POSTGRES_PASSWORD=<임의값> -e POSTGRES_DB=noldaga -p 127.0.0.1:15436:5432 pgvector/pgvector:pg17`
2. 마이그레이션을 적용합니다: `DB_MIGRATION_DSN=postgresql://postgres:<임의값>@127.0.0.1:15436/noldaga python -m backend.shared.db.migrate`(001~040)
3. 마이그레이션이 만든 `noldaga_app`·`noldaga_service` 역할에 임의 비밀번호를 줍니다(`ALTER ROLE ... PASSWORD`).
4. `TEST_DB_URL`(service 역할)·`TEST_DB_APP_URL`(app 역할)·`TEST_DB_MIGRATION_URL`(postgres)을 그 DB로 맞추고, AGENTS.md 8절의 pytest 명령으로 `backend/tests` 전체를 한 번만 돌립니다.
5. 끝나면 컨테이너를 지웁니다(`docker rm -f w69-testdb`). 비밀번호는 저장소에 남기지 않습니다.

## 4. 결함

| 결함 ID | 시험 | 증상 | 막음 | 담당 | 발견일 | 인계일 | 수정 커밋 | 재시험 |
|---|---|---|---|---|---|---|---|---|
| W69-D01 | (W69 대상 밖, 귀가 A04·A06) | `api/test_assistant_route_postgres` 9건 중 8건 실패: 귀가 결과가 `unavailable`(`ROUTE_UPSTREAM_ERROR`). 원인: 경로 조회 뒤 결과를 Redis에 남기는 `record_sync_result`(yejin `6a90f811`, 12/17)가 시험용 가짜 Redis(`with` 문·`eval` 없음)에서 TypeError를 내고, 기록 함수가 Redis·OS·값 오류만 잡아 귀가 결과까지 실패로 바뀜. 이분 탐색으로 `6a90f811`부터 실패 확인(12/17 main `5619b8a6`은 9건 통과). 실제 Redis에서는 재현 안 됨 | 아니오 | R03(시험)·R01(`api_call_status.py`) | 12/21 | 12/21 | ohyun `fad3f653`(상태 기록 실패를 경로 결과와 분리) | 12/22 통과(ohyun `bdf0d414`, 9건). 수정은 main `71129fdb`(12/22 11:42)에 들어감. **12/22 main `c80e4b06` DB 재시험: 9건 중 7건 실패, 원인이 달라 W69-D09로 따로 적음**(`runs/r11_main_c80e4b06/D01.out`). 원래 증상(`ROUTE_UPSTREAM_ERROR`)은 나오지 않음 |
| W69-D02 | (W69 대상 밖, A2) | `api/test_a2_agent_local::test_baseline_from_real_db_reaches_diagnosis`: 진단 입력 `baseline_30s`에 `complete` 키가 없음(KeyError). 12/17 main `5619b8a6`에서도 같은 실패 | 아니오 | R06(시험 작성) | 12/21 | 12/21 | dayoung `5f004a42`(시험 기대값 정정, 제품 코드 변경 없음) | 12/22 통과(5건, ohyun `bdf0d414` 위), dayoung `5f004a42`는 main `c80e4b06`에 아직 없음. main 재시험(12/22)은 예상대로 5건 중 1건 실패(`runs/r11_main_c80e4b06/D02.out`) |
| W69-D03 | (공통) | `api/test_step1_common::test_R5_no_external_calls`: 모의 API 안 네트워크 호출 2곳. `healing/executor.py`는 프로세스 안 `MockTransport`라 외부로 안 나감(감시 시험 허용 목록에 이 방식이 없음). `services/meeting_place_keyword.py`는 `ASSISTANT_PROVIDER`가 openai·db이고 키가 있을 때만 OpenAI를 부르는데 실제 공급원 목록에 없음. 둘 다 yejin 12/18 커밋 | 아니오 | R03(감시 시험)·R01 | 12/21 | 12/21 | ohyun `fad3f653`(`MockTransport` 허용, `meeting_place_keyword.py`는 실제 API 모듈로 분류 — 모의 모드에선 호출 안 함 확인) | 12/22 통과(ohyun `bdf0d414`). 수정은 main `71129fdb`에 들어갔으나 **같은 시험이 다른 원인으로 다시 실패**: 새 파일 `services/route_road_context.py:41`의 `httpx2.AsyncClient`가 허용 목록 밖(main `71129fdb` 전체 시험, 12/22) |
| W69-D04 | (W128) | `api/test_notify::test_chat_report_scope_audit_and_moderation`: 신고 상세 응답에 `moderation` 칸이 추가돼 기대값과 다름. 12/18부터 알려진 차이 | 아니오 | R06 | 12/18 | 12/21 | ohyun `962e803d`(시험 기대값에 `moderation` 반영) | 12/22 통과(ohyun `bdf0d414`). **12/22 main `c80e4b06` DB 재시험 통과**(1건, `runs/r11_main_c80e4b06/D04.out`) |
| W69-D05 | DEMO-TC-02·04, HEAL-TC-08 | 관리자 "모의 시험" 격리 장애 주입 B-2(혼잡 정보 API 일부 장애)가 `8615fc6d`에서 복구 제안 보류(`model_deferred`) → "실행 오류로 장애 해제" → 미해결로 끝남(감지부터 0초). `a91ec249` 백엔드로 같은 조작은 R6 기능 축소 → 제한 운영(6/6단계, 40초). 원인 추정: `8615fc6d`가 `healing_service`를 `W48RecoveryPolicy`로 바꿨는데, 축제 격리 시연(DEMO_B1·B2·C1·C2) 허용 규칙은 `MockA2Policy`(`services/healing.py` 574행~)에만 있음. 화면은 규칙 판단인데도 "Recovery 모델이 … 보류"라고 표시. 12/22 main `43b2d4db` 재시험도 같음(`runs/r4_demo02_43b2d4db`) | 예(Auto-Healing 시연) | R06 | 12/21 | 12/22 | yubeen `071fb346`(`healing/policy.py` `W48RecoveryPolicy`에 시연 허용 규칙 복원 — `APP_ENV=local`·실험 모드·모의 경로·`DB_HOST=db`·주입 시험·시나리오별 장애 영역이 모두 맞을 때만, 운영 정책 그대로) | 12/22 `43b2d4db` 재시험 실패 → 12/22 `071fb346` 재시험 통과(B-1·B-2·C-1·C-2 모두 6/6). main `71129fdb`에 들어감, R06 해결 확인(12/22) |
| W69-D06 | TC-12, DEMO-TC-07 | 서울 축제인데 혼잡 구역 연결이 없는 경우에도 서울 밖과 같은 "이 지역은 아직 지원하지 않아요" 표시. API는 `notices`로 "이 축제는 검증된 혼잡 구역 연결이 없어요"를 주지만 화면(`LiveInfoSection.tsx`)이 `status`만 봄 | 아니오(사소) | R01 | 12/21 | 12/22 | yejin `281d434a`(API `notices` 문구 우선, 없으면 서울은 "이 축제의 주변 혼잡 정보를 제공하지 않아요") | 12/22 통과(화면: 서울 미매핑 "이 축제는 검증된 혼잡 구역 연결이 없어요", 부산 "이 지역은 아직 지원하지 않아요" — 둘 다 API 문구와 같음), main 병합 대기 |
| W69-D07 | DEMO-TC-01 | 축제 상세 "주변 지역 혼잡" 카드에 관측 시각·출처가 없음(지도 탭에는 "서울시 관측 …" 있음). 같은 화면의 날씨 카드는 관측 시각 표시 | 아니오(사소) | R01 | 12/21 | 12/22 | yejin `281d434a`(구역별 관측 시각·출처 추가) | 12/22 통과(화면, 응답 가로채기 3가지: 모의·실제 출처·주변 구역 모두 관측 시각·출처 표시), main 병합 대기 |
| W69-D08 | DEMO-TC-03·08·12 | 관리자 격리 시험의 혼잡 원본 장애(시연이 아닌 B1 연결 실패·B2 일시 500·B3 시간 초과·B4 429·B5 오래된 관측) 5종이 모두 진단 저장 직후 복구 제안 보류(`model_deferred`) → 복구 계획 없음 → 주입 해제 실패 → `unresolved`. 정책 전환 전 `a91ec249`는 B2 `normal_recovered`, B1 `valid_cache`. 원인(코드): 서비스 정책 `W48RecoveryPolicy`(`healing/policy.py`)가 `valid_cache_serve`를 "기본 메모리 캐시 외 독립 복구 토글 미제공"으로 거부하고 `bounded_retry`·`circuit_breaker`는 허용 목록에 없음. 이 규칙들은 `MockA2Policy`(`services/healing.py` 608~642행)에만 있음. `071fb346`은 시연 4종(DEMO_B1·B2·C1·C2) 규칙만 되살려 이 경우는 해당 없음. D05와 같은 종류 | 아니오(시연 4종은 동작) | R06 | 12/22 | 12/22 | | |
| W69-D09 | (W69 대상 밖, 귀가 A04·A06) | `api/test_assistant_route_postgres` 9건 중 7건 실패(main `c80e4b06`). 6건: 에이전트 워커가 내부 헤더로 귀가 경로를 접수하면 접수 응답(202) 본문에 경로 접근 토큰 `route_access_token`이 들어감. 시험은 "내부 요청 응답에는 토큰 없음"을 확인. 원인(코드): `services/real_routes.py` `_submit_registered`에서 이전(`bdf0d414`) 첫머리의 "에이전트 실행(`run_id`)이면 토큰 없이 접수 응답" 분기가 카카오 동기 처리(`kakao_sync`) 조건과 함께 아래로 옮겨져, 같은 `_accepted_payload(..., record.access_token)` 줄로 감. 1건: 응답에 새 칸이 생겨 기대값과 다름. 에이전트 도구(`agents/tools/__init__.py`)는 받은 토큰을 내부에 저장하고 에이전트 출력에서는 지우므로 모델 출력으로 바로 나가지는 않음. 의도한 변경인지 확인 필요 | 아니오 | R06(코드)·R03(시험) | 12/22 | 12/22 | | |
| W69-D10 | TC-10 | 축제 상세·현장 모드의 주변 지역 혼잡 카드에 혼잡 기준 시각이 없음. API 응답에는 `observed_at`과 "기준 HH:MM KST" 안내가 있으나 화면(`features/festivals/live-info/LiveInfoSection.tsx` 혼잡 카드)이 쓰지 않음. 서울 혼잡은 관측 시각이 있는 값이라, 시각이 없으면 지금 상태로 오해할 수 있음 | 아니오 | R01 | 12/22 | 12/22 | | |
| W69-D11 | TC-11, DATA-TC-06 | 12시간 전망과 방문 집중 예측이 사용자 화면에 없음. 전망은 서버가 `forecast=[]`로 고정(`services/seoul_crowd.py:247`), 방문 예측 API(`/festivals/{id}/visit-forecast`)는 정상이지만 사용자 화면에서 부르지 않음. 요구사항(현재와 전망 구분, 예측과 혼잡 분리)대로 보여 줄지, 범위에서 뺄지 결정 필요 | 아니오 | R06(결정)·R01(화면)·R02(서버) | 12/22 | 12/22 | | |
| W69-D12 | AT-01 | 축제 상세 "운영·교통 공지" 카드에 공지 출처(`source_url`)와 원문 게시 시각(`source_published_at`)이 없음. API 응답에는 둘 다 있으나 화면(`features/festivals/live-info/LiveInfoSection.tsx`)은 적용 기간만 씀. 수용 기준은 "원문·출처·게시/효력 시각 표시" | 아니오 | R01 | 12/22 | 12/22 | | |

## 5. 정할 것

- **결함 D01의 고칠 곳(12/22 정해짐):** R03이 `real_routes.py`에서 상태 기록 호출을 감싸 실패해도 경고 로그만 남기고 귀가 결과는 그대로 두는 방식으로 고쳤습니다(ohyun `fad3f653`). `record_sync_result` 자체는 바꾸지 않았습니다.

- **실제 호출:** TourAPI·서울시·기상청은 무료지만 하루 사용량이 있습니다. TMAP(DATA-TC-01 가는 길)은 팀 공지 뒤에만 씁니다. 키는 사용자가 직접 넣습니다.
- **해당 없음:** TC-33·34는 R06 승인(12/22)으로 해당 없음 처리했습니다(사유는 각 행). 남은 후보 DEMO-TC-09(검증된 대체 공급원 없음)·DEMO-TC-11(사전 예측 기능 없음)은 R06 확인 뒤 확정합니다.
