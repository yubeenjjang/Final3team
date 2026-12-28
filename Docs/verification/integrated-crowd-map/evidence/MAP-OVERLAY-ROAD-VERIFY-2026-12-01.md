# 통합 혼잡 지도 UI·도로 소통 검증 결과

- 검증일: 2026-12-01 (KST)
- 작업 브랜치: `yubeen`
- 검증 기준 커밋: `9887cef1e8d63494bed205973e464eeabdf733a6`
- 범위: 로컬 코드 수정·검증 및 학원 서버 읽기 전용 조회
- 미수행: 학원 서버/운영 DB 변경, 다른 브랜치 변경·병합

## 결론

1. `지하철역 등 30곳` 배지가 인파 버튼을 가린 원인은 배지의 절대 위치 기준이 지도 영역이 아니라 버튼을 포함한 전체 `section`이었던 것이다. 배지를 지도 전용 `relative` 래퍼 안으로 옮기고 `pointer-events-none`을 적용했다. PC와 모바일에서 버튼 좌·중·우를 포함한 5개 지점을 모두 클릭해 정상 전환되는 것을 확인했다.
2. 학원 서버의 `road_link_geometry_unverified`는 실행 중 좌표 검증에서 새로 발생한 오류가 아니다. 학원 서버 응답은 도로 구현 전 `main` 코드의 고정 기본 응답과 일치한다. `yubeen`의 도로 구현 커밋 `0252602`가 배포 코드에 포함되지 않은 것이 직접 원인으로 판단된다.

## 1. 시설 건수 배지와 인파 버튼 겹침

### 원인

기존 구조는 다음과 같았다.

- 버튼과 지도가 같은 `relative section` 안에 있었다.
- 시설 건수 배지는 `absolute left-3 top-3 z-10`이었다.
- 따라서 `top-3`의 기준점이 지도 상단이 아니라 버튼 영역을 포함한 섹션 상단이었다.
- `z-10` 배지가 버튼 위에 놓여 배지와 겹치는 버튼 영역의 포인터 입력을 가로챌 수 있었다.

### 수정

변경 파일: `frontend/src/features/festivals/map/FestivalMapView.tsx`

- 카카오맵/대체 지도와 시설 건수 배지를 별도의 `relative` 래퍼로 묶었다.
- 배지를 그 래퍼 내부로 이동하여 `top-3`가 지도 상단을 기준으로 계산되게 했다.
- 배지는 정보 표시 전용이므로 `pointer-events-none`을 추가했다.
- `z-10`은 지도 위 표시를 위해 유지했다. 버튼은 지도 래퍼 밖에 있으므로 더 이상 z-index 경쟁이 없다.

### PC·모바일 재검증

학원 서버의 광화문 축제 시설 API를 읽기 전용으로 연결한 로컬 `yubeen` 프론트에서 검증했다. 동일 요청의 시설 응답은 총 30건이었다.

| 항목 | PC | 모바일 |
|---|---:|---:|
| viewport | 1280 × 900 | 390 × 844 |
| 인파 버튼 세로 범위 | 344.5–376.5px | 332.5–364.5px |
| 시설 배지 세로 범위 | 397.5–426px | 408.5–437px |
| 실제 겹침 | 없음 | 없음 |
| 배지 `pointer-events` | `none` | `none` |
| 버튼 hit-test | 너비의 5%, 25%, 50%, 75%, 95% 모두 버튼 | 동일 |
| 실제 클릭 ON/OFF 전환 | 5개 지점 모두 성공 | 5개 지점 모두 성공 |

추가 자동 검증:

- `FestivalMapView.test.tsx`: 8개 테스트 통과
- TypeScript `tsc --noEmit`: 통과

## 2. 학원 서버 도로 소통 0건 원인

### 학원 서버 읽기 전용 확인

2026-12-01에 다음 두 서울 축제의 `/crowd-map`을 조회했다.

- 서울라이트 광화문: 인파 구역 2개 `ok`, 도로 0개
- 강남 미디어 윈터페스타: 인파 구역 1개 `ok`, 도로 0개

두 응답의 도로 레이어는 모두 아래와 같았다.

```json
{
  "status": "unavailable",
  "features": [],
  "reason": "road_link_geometry_unverified"
}
```

서버 헬스 응답은 `status: ok`, `version: 0.1.0-mock`이었으나 Git SHA나 이미지 태그는 제공하지 않아 배포 커밋을 API만으로 확정할 수는 없다.

### `road_link_geometry_unverified` 발생 조건

현재 `main`/`origin/main`의 `backend/api/services/crowd_map.py`는 서울 요청의 도로 레이어를 처음부터 다음 고정값으로 만든다.

```python
"road_traffic": {
    "status": "unavailable",
    "features": [],
    "reason": "road_link_geometry_unverified",
}
```

해당 브랜치에는 `seoul_road_traffic` 공급자와 서비스 파일도 없다. 즉 이 문자열은 실제 도로 좌표를 읽고 검증하다 실패했을 때 만들어지는 런타임 오류 코드가 아니라, 도로 링크 도형이 아직 검증·연결되지 않았던 버전의 고정 안내 사유다.

학원 서버의 응답 모양이 이 `main` 코드와 정확히 일치하고, `yubeen` 응답 구조와는 다르므로 학원 서버에 도로 구현 커밋이 반영되지 않은 것으로 판단된다.

### `yubeen`의 도로 활성 조건과 설정

`yubeen`에서는 다음 조건이 모두 충족돼야 실제 도로 API를 호출한다.

1. 축제가 서울 지역이다.
2. `CROWD_PROVIDER=real`이다.
3. 축제에 승인된 서울 실시간 도시데이터 구역 매핑이 하나 이상 있다.
4. `ROAD_TRAFFIC_PROVIDER` 값이 정확히 `real`이다. 미설정, 빈 문자열, `mock`, 대소문자가 다른 값은 비활성이다.
5. `SEOUL_OPEN_API_KEY`가 설정돼 있고 서울 열린데이터광장 API 호출이 가능하다.

`infra/deployment/compose.yaml`은 호스트의 `ROAD_TRAFFIC_PROVIDER`를 API 컨테이너에 전달한다. 다만 도로 코드가 없는 `main` 버전에서는 환경 변수를 `real`로 지정해도 도로 레이어가 활성화되지 않는다.

### `yubeen` 도로 링크 좌표 검증 로직

서울 citydata XML 한 구역을 다음 순서로 검증한다.

- 응답 루트와 `RESULT.CODE=INFO-000`, 요청 구역 코드가 일치해야 한다.
- `ROAD_TRAFFIC_STTS`와 관측 시각이 있어야 한다.
- 각 링크의 ID는 숫자이고, 혼잡 단계는 `원활/서행/정체` 중 하나여야 한다.
- 속도는 유한한 숫자이며 0–200km/h 범위여야 한다.
- `XYLIST`의 각 점을 `경도_위도`로 해석한다.
- 모든 좌표는 유한값이며 `126 ≤ 경도 ≤ 128`, `37 ≤ 위도 ≤ 38`이어야 한다.
- 링크 하나에 좌표가 2점 이상이어야 하며, 응답 전체에 링크가 하나 이상 있어야 한다.
- GeoJSON에는 `[경도, 위도]` 순서로 게시한다.

현재 구현은 링크 하나라도 위 조건을 어기면 해당 구역 응답 전체를 거부한다. 서비스는 예외를 외부로 노출하지 않고 `status: unavailable`, 빈 `features`로 바꾼다. 따라서 `yubeen`에서 실제 좌표 파싱 실패가 발생해도 `reason: road_link_geometry_unverified`가 생성되지는 않는다.

검증 결과:

- 정상 샘플 좌표 파싱
- 범위 밖 좌표 거부
- 15분 초과 데이터 `stale`
- 인파 실패와 도로 레이어의 독립 처리
- 지도 API의 도로선 게시

위 5개 백엔드 테스트가 모두 통과했다. 로컬 실데이터 검증에서 확인했던 93개 링크 결과와도 구현 경로가 일치한다.

### 서버 코드 버전 차이

| 항목 | 학원 서버와 일치하는 `origin/main` | 현재 `yubeen` |
|---|---|---|
| 기준 커밋 | `65d6a42` | `9887cef` |
| 도로 구현 커밋 포함 | 없음 | `0252602` 포함 |
| 도로 provider/service | 없음 | 있음 |
| 기본 도로 reason | `road_link_geometry_unverified` 고정 | `no_approved_mapping`에서 조건별 갱신 |
| `ROAD_TRAFFIC_PROVIDER` 사용 | 안 함 | 값이 정확히 `real`인지 검사 |
| 실제 링크 출력 | 불가능 | 조건 충족 시 가능 |

학원 서버가 실제로 어느 SHA를 배포했는지는 헬스 API가 SHA를 반환하지 않으므로 담당자의 배포 기록 확인이 필요하다.

## 학원 서버 담당자 확인 요청 항목

아래 항목은 값 자체나 API 키를 공유하지 말고, 설정 여부와 배포 상태만 확인하면 된다.

1. 현재 API 컨테이너의 Git SHA 또는 이미지 태그가 무엇인지
2. 도로 구현 커밋 `0252602` 또는 동일 코드가 배포 이미지에 포함됐는지
3. 배포 환경의 `CROWD_PROVIDER`와 `ROAD_TRAFFIC_PROVIDER`가 각각 정확히 `real`인지
4. `SEOUL_OPEN_API_KEY`가 API 컨테이너에 설정됐는지(키 값 공유 금지)
5. 환경 변수 변경 후 API 컨테이너를 재생성/재시작했는지
6. 컨테이너에서 `openapi.seoul.go.kr:8088`로 아웃바운드 연결이 가능한지
7. 서울 citydata 호출의 쿼터 소진 또는 응답 파싱 오류 로그가 있는지
8. 배포 후 광화문 축제 `/crowd-map` 응답에서 `road_traffic.features`가 0보다 큰지

담당자에게 보낼 핵심 문구:

> 현재 학원 서버의 `road_link_geometry_unverified`는 좌표 검증 실패 로그가 아니라 도로 구현 전 `main` 코드의 고정 응답과 일치합니다. 배포 SHA/이미지 태그와 `0252602` 포함 여부를 먼저 확인해 주세요. 포함돼 있다면 `CROWD_PROVIDER=real`, `ROAD_TRAFFIC_PROVIDER=real`, 서울 API 키 설정 여부와 컨테이너 재생성 여부, 서울 API 아웃바운드/파싱 로그를 확인해 주세요. 키 값은 공유하지 않아도 됩니다.

## 변경 파일과 Git 상태

이번 작업에서 변경한 파일:

- `frontend/src/features/festivals/map/FestivalMapView.tsx`
- `Docs/verification/integrated-crowd-map/evidence/MAP-OVERLAY-ROAD-VERIFY-2026-12-01.md`

작업 전부터 존재한 별도 변경 및 로컬 산출물은 수정하지 않았다.

- `backend/api/routers/health.py`
- `frontend/tsconfig.json`
- `.local_verify_crowd_quota.json*`
- `.tmp/`
- `output/` 아래 로컬 CSV

커밋·푸시는 수행하지 않았다.
