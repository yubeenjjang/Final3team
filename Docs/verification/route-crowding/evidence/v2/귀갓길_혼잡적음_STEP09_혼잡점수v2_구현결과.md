# STEP 09 혼잡 점수 v2 및 추천 보호 정책 구현 결과

## 작업 기준

- 작업 브랜치: `backup/yubeen-crowd-map`; 시작 HEAD: `ca20ae5f7a15cc891b72512b2d0a8f3aaf96881c`.
- 시작 시 worktree와 `git status`를 확인했다. STEP 05~07 및 기존 미커밋·미추적 파일을 보존했다. `origin/main`은 읽기 전용으로만 참고했다.
- 실제 외부 API 호출 **0회**. DB·프론트엔드·환경변수는 수정하지 않았고 commit, push, merge, rebase, cherry-pick, 브랜치 생성도 하지 않았다.

## 변경 및 신규 파일

| 파일 | 내용 |
| --- | --- |
| `backend/api/services/route_crowding_v2.py` (신규) | 독립된 `crowd-v2` P/S/T/F 점수와 추천 보호 정책 |
| `backend/api/services/route_crowding.py` (수정) | STEP 05~07 내부 근거 수집 후 v2 평가를 호출하는 선택적 진입점. 기존 A04/A05/v1 흐름에서는 호출하지 않음 |
| `backend/tests/routes/test_route_crowding_v2.py` (신규) | 가중치·관측률·동점·보류 판정 합성 테스트 11개 |
| 이 보고서 (신규) | 구현·검증·교차 검토 목록 |

## 점수와 근거 통합

STEP 05의 보행 주변 인구 **P 부분 점수**, 시간·거리 관측률 및 접근 보행 누락, STEP 06의 역 주변 인구 **S 부분 점수**, 신선한 관측률 및 중복 제거 후 실제 반영 지점 수, STEP 07의 도로 기하 진단과 `R=null`을 사용한다. `T=min(100,(후보 소요 시간−전체 최단시간)/전체 최단시간×100)`, `F=min(100,환승 횟수/3×100)`이다. 모든 v2 점수는 **낮을수록 우선**한다. 인구 단계→P/S 변환은 STEP 05·06의 잠정 정책을 그대로 쓴다. 교통 돌발 신규 점수는 포함하지 않았다.

가중치 후보는 다음처럼 분리했다.

| 용도 | P | S | R | T | F |
| --- | ---: | ---: | ---: | ---: | ---: |
| 확장용 제안, 현재 미적용 | 35% | 25% | 20% | 15% | 5% |
| 중간 발표용 잠정 비교 | 43.75% | 31.25% | 해당 없음 | 18.75% | 6.25% |

현재 잠정 비교는 **보행+지하철**로 수단 구성이 같은 후보에만 적용한다. 버스는 R이 적용 대상인데 미검증이므로 도로 결측을 이유로 20%를 다른 신호에 재분배하지 않는다. 지하철역 S가 해당 없음인 도보 단독 후보에도 위 고정 가중치를 임의 적용하지 않는다. 두 가중치 모두 검증된 최적값이 아니다.

## 추천 보호 정책

- 적용 P의 **시간·거리 관측률**, S의 신선한 인구 관측률이 각각 60% 이상이어야 한다. S는 중복 제거 후 실제 점수 반영 지점도 1개 이상이어야 한다. 중복은 조회 실패로 세지 않지만 S 전부 중복이면 점수는 `null`이다.
- 카카오 등 첫·끝 접근 보행 누락 가능성이 표시되면 제공된 leg의 관측률이 높아도 비교 후보로 쓰지 않는다. `unknown`, `stale`, `unsupported`, `not_applicable`은 0점이 아니다.
- 비교 가능한 후보가 2개 이상이고 수단·신호 구성이 같아야 한다. 후보 간 P 시간·거리 및 S 관측률 격차가 각 20%p 이하여야 한다.
- 각 비교 후보의 전체 최단시간 대비 우회는 **15분 이하이면서 30% 이하**여야 한다. 동점은 소요 시간, 환승 수, 원래 후보 순서로 정한다.
- 조건 충족 시 `crowd_comparison_status=compared`, `score_version=crowd-v2`, 종합점수, 추천 후보 ID와 근거를 내부 결과로 반환한다. 충족하지 못하면 `insufficient`, **모든 후보 종합점수 `null`**, 추천 ID `null`, 입력 기본 순서를 반환한다.
- 실제 관측과 합성 테스트 근거를 `evidence_kind`와 `is_mock`으로 구분한다. 출처가 불명확하거나 합성을 실관측으로 선언하면 비교를 보류한다.

이 함수는 후보 입력을 수정하거나 API 응답을 변경하지 않는다. STEP 05~07 조회의 예외는 선택적 진입점에서 `insufficient`로 격리한다. 기존 `route_crowding_score.py`의 v1 높은 점수 우선 정책과 `route_comparison.py`의 기존 추천 연결은 변경하지 않았다.

## 합성 계산 예시

최단 20분·환승 0회인 A의 P=80, S=80이면 T=0, F=0, v2 점수는 `80×0.4375 + 80×0.3125 = 60.00`이다. 24분·환승 1회인 B의 P=20, S=20이면 T=20, F≈33.33이고 점수는 `20×0.4375 + 20×0.3125 + 20×0.1875 + 33.33×0.0625 ≈ 20.83`이다. 두 후보의 P/S 관측률이 각각 80%이고 다른 보호 조건을 충족하면 **B가 우선**이다. 이는 합성 근거의 정책 테스트이지 실제 추천 성능 결과가 아니다.

한 후보의 P 관측률이 59.99%이면 60% 미달이다. 또는 두 후보의 P 관측률이 60.0%와 80.1%이면 격차 20.1%p로 제한을 넘는다. 두 경우 모두 `insufficient`, 종합점수 `null`, 기본 순서 유지다. 첫·끝 보행 누락, S 전부 중복, 버스 R 미확정, 과도한 우회도 각각 추천 보류로 검증했다.

## 테스트 결과와 환경

- `.venv\Scripts\python.exe -m pytest backend/tests/routes/test_route_crowding_v2.py -q` → **11 passed**.
- STEP 05~07, 기존 v1 귀갓길·역 매칭·서울 구역·도로 소통 회귀를 포함한 실행 → **64 passed, 0 failed**.
- WSL 상태 확인이 실패해 이 환경에서 Linux 실행은 하지 못했다. Windows 가상환경은 POSIX `fcntl`을 제공하지 않으므로 기존 도로 서비스 회귀 실행 시 **테스트 프로세스 메모리에서만** `fcntl`을 임시 대체했다. 저장소 파일에는 이 대체물을 추가하지 않았다. 이는 Linux 환경에서 해당 회귀를 직접 실행한 결과는 아니다.
- 변경 파일의 `git diff --check`와 브랜치·HEAD·status를 종료 전에 확인한다.

## 기존 기능 영향, 남은 문제와 STEP 10

현재 v1 추천, A04/A05 응답, 통합 혼잡 지도, 도로 소통 원천 서비스, 교통 돌발 기능을 변경하지 않았다. 이번 v2 결과는 내부 계산만 가능하며 외부 API 응답으로 내보내지 않는다. 실제 경로·관측의 추천 가능률과 가중치 적절성은 이번 무호출 단계에서 미검증이다. 카카오 첫·끝 도보와 도로 링크 정확도 문제도 남아 있다. STEP 10에서는 응답 계약, 공급자별 동기 흐름과 실패 시 기본 경로 유지, 실제 호출·지연 예산을 별도 승인 후 검증해야 한다. STEP 10 구현은 이번 작업에 포함하지 않았다.

### STEP 05~09 교차 검토 대상

소스: `backend/api/services/route_walk_population.py`, `route_station_population.py`, `route_road_mapping.py`, `route_crowding_v2.py`, `route_crowding.py`, 기존 `route_crowding_score.py`, `route_comparison.py`, `metro_station_access.py`, `seoul_areas.py`, `seoul_crowd.py`, `seoul_road_traffic.py`, `backend/api/providers/seoul_road_traffic.py`.

테스트: `backend/tests/routes/test_route_walk_population.py`, `test_route_station_population.py`, `test_route_road_mapping.py`, `test_route_crowding_v2.py`, 기존 `test_route_crowding_score.py`, `test_route_crowding_integration.py`, `test_route_comparison.py`, `test_metro_station_access.py`, `backend/tests/crowd/test_seoul_areas.py`, `test_seoul_road_traffic.py`.
