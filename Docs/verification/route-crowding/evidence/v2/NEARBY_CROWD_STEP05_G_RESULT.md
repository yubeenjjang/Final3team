# NEARBY CROWD STEP 05-G — 시설 식별 차단 해소

## 확인한 원본과 연결

- BIS 원본은 WSL `/home/yubeen/work/noldaga-data/road_source`의 `bus_routes.csv`, `bus_stops.csv`, `bus_route_links.csv`, `bus_route_nodes.csv`이다. 네 파일 수정 시각은 2026-12-17이며 SHA-256 앞 20자는 순서대로 `b7915c9076a921e17395`, `f2018bc1655410e23fa1`, `7518a17c65ccf7c39c1d`, `9560f790cf37011d442a`다.
- 기존 로더로 노선 1,364개·정류장 좌표 60,357개와 3412번 노선(`100100224`)을 오프라인 확인했다. STEP 02 시설 로더와 STEP 49 어댑터 로더 모두 같은 원본 경로에서 로드됐다.
- 실행 중인 `nol-api`에는 위 원본이 `/app/output/road_source`로 마운트되어 있다. STEP 05-F 로컬 worktree에는 `output/road_source`가 없어 당시 `missing_bus_catalog` 6건이 발생했다.
- 실측 전용 `.env.nearby-crowd-measure`에 `ROUTE_TOPIS_ROAD_DATA_DIR`, `ROUTE_ROAD_SOURCE_DIR`를 기존 외부 폴더로 지정하고 쿼터 경로 3개를 기존 `/home/yubeen/.local/state/noldaga/` 기록으로 연결했다. 원본 복사·쿼터 초기화는 하지 않았다.

## 변경

- `backend/api/services/route_nearby_facility.py`: 카카오가 지하철 정류장 이름만 준 경우, 원래 공급자 경로선 양 끝점을 임시 좌표 근거로 사용한다. 공식 역 마스터의 역명·노선·고유성·기존 500m 한도·경로 방향을 모두 확인한다. 공급자 부분 좌표나 ID 충돌은 보정하지 않고 거부한다.
- `backend/api/providers/kakao_walk.py`: 선택적으로 활성화된 실제 도보 경로 보완의 추가 호출 상한을 여정당 4회에서 **2회**로 낮췄다. 실측 전용 환경에서만 `KAKAO_ACCESS_WALK_ENABLED=true`로 설정했다. 기존 양 끝점·경로선·거리 검증에 실패하면 도보 연결은 여전히 보류한다.
- `backend/api/services/route_nearby_crowd.py`: 시설 탐색·구역 매핑·CityData·연결 검증의 `timing_ms`를 결과에 기록한다. STEP 05-F 방문 10.076초의 과거 응답은 단계별 시간이 없어 원인을 소급 확정할 수 없다. 다음 실측에서 기존 공급자·v2 타이머와 함께 분리 계측할 수 있다.
- `backend/api/services/route_comparison.py`와 주변 판정: 동급 혼잡에서 시간순 후보를 고를 때 `crowd_advantage=false`, `selection_basis=duration_tiebreak` 및 ‘혼잡 우위는 없고’라는 사유를 표시한다. 혼잡 등급 우위 선택은 `lower_crowd_level`로 구분한다. 기존 5유형 UI와 v2 코드는 유지했다.
- 1km 시설 탐색, 45분 신선도, 우회 제한, 공식 매칭 거리 기준은 변경하지 않았다. 임의 좌표·경로 생성이나 미관측 구역의 여유 판정은 추가하지 않았다.

## 검증

- 외부 API 없이 새 역명만 있는 정류장의 경로선 식별, 부분 좌표·역방향 거부, 도보 최대 2회, 동급 시간 선택 표시와 단계별 계측을 시험했다. 관련 오프라인 표적 시험 **58건 통과**.
- STEP 02~05-E, 5유형, v2, 카카오 도보, 지하철·버스 식별 회귀 **240건 통과, 1건 건너뜀, 실패 0건**. `git diff --check` 및 수정 파일 구문 검사 통과.
- 기존 3412번 공개 BIS 시험은 테스트가 worktree의 고정 `output/road_source` 경로만 확인해 1건 건너뛴다. 외부 원본에 두 로더를 직접 연결해 별도로 확인했다.
- STEP 49 확장 시험은 worktree에 없는 외부 `open_data`·`road_source`·`sdot_source` 고정 경로로 4건 실패(나머지 241건 통과). 임시 심볼릭 링크 생성은 자동 승인 검토가 STEP 05-G의 이전 읽기 전용 지침을 근거로 거부해 수행하지 않았다. 원본 파일은 변경되지 않았다.

## 남은 제한

- STEP 05-F 실제 카카오 후보를 재호출하지 않았으므로 시설 식별률·도보 연결률의 개선 수치는 아직 없다. 선택적 도보 호출 2회가 먼저 반환된 다른 후보나 축제 반대쪽에 쓰일 수 있어 축제 쪽 연결 성공을 보장하지 않는다.
- 방문 10.076초 병목은 다음 승인된 실측에서 새 단계별 시간과 기존 공급자·v2 시간을 함께 수집해야 특정할 수 있다.
- 코드·실측 전용 설정·테스트·이 결과서 외 운영 DB·Redis·Docker는 건드리지 않았다. 실제 API 호출, 커밋·푸시는 하지 않았다.
