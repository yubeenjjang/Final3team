# 12/31 배포 기록과 12/30 W72 근거 대조

## 배포 기록

| 구분 | 배포 대상 SHA | 성공 기록(KST) | 출처 |
| --- | --- | --- | --- |
| 12/30 W72 시험 배포 | `6fddfb9d739972579d0b7cf11b7b831c2b0fa8f2` | 17:28:01 | [CD 실행](https://github.com/yubeenjjang/Final3team/actions/runs/52711283146), [대상 검사](https://github.com/yubeenjjang/Final3team/actions/runs/52711283146/job/163133883782), [배포 로그](https://github.com/yubeenjjang/Final3team/actions/runs/52711283146/job/163134026251) |
| 12/31 최신 성공 배포 | `16e439e7241454124a2cad071a24396c7e7250b2` | 16:40:19 | [CD 실행](https://github.com/yubeenjjang/Final3team/actions/runs/52924983574), [대상 검사](https://github.com/yubeenjjang/Final3team/actions/runs/52924983574/job/163853838017), [배포 로그](https://github.com/yubeenjjang/Final3team/actions/runs/52924983574/job/163853939774) |

두 CD 모두 검사와 배포가 성공했습니다. 검사 로그의 SHA, 배포 로그의 `all` 대상과 웹·API·에이전트 워커 재생성·시작을 확인했습니다. 같은 배포에서 빌드한 버전 태그와 배포 직후 Compose 목록의 `:latest` 별칭은 아래와 같습니다.

| 서비스 | Compose 표시 | 12/30 버전 태그 | 12/31 버전 태그 |
| --- | --- | --- | --- |
| `nol-web` | `nol-frontend:latest` | `nol-frontend:261230-1724` | `nol-frontend:261231-1639` |
| `nol-api` | `nol-backend:latest` | `nol-backend:261230-1724` | `nol-backend:261231-1639` |
| `nol-agent-worker`·`nol-healing-worker` | `nol-agents:latest` | `nol-agents:261230-1724` | `nol-agents:261231-1639` |

현재 컨테이너의 이미지 ID·다이제스트와 개별 격리 시험 워커의 실행 이미지는 미확인입니다. GitHub Actions의 보존 로그를 사용했습니다.

## W72 시험 판정의 범위

- 필수 48개 중 **통과 28·부분 14·실패 0·미실행 6**입니다. 최초 집계는 `6fddfb9d` 확인 25개, 이전 배포본 인용 17개, 미실행 6개입니다. 후속 통합 시험에서도 TC-24·RAG-TC-04는 `5f4147cb` 판정을 이어 썼습니다. [W72 시험표](../w72/README.md), [공개 회귀](../w72/public_6fddfb9d.md), [통합 시험](../w72/integration_6fddfb9d.md).
- **첫 화면:** TC-39에서 폰·PC의 `/assistant`는 HTTP 200, 가로 넘침 0입니다. 이 읽기 시험은 일부 외부 사진을 대체했습니다. [화면 조회](../w72/runs/integration_6fddfb9d/public_read.json).
- **질문과 답변:** AT-02 세 문항의 A06 접수와 완료 응답에 답변·근거가 기록됐습니다. 클릭부터 브라우저 답변 표시까지 연결한 캡처는 미확인입니다. [A06 원자료](../w72/runs/public_chat_6fddfb9d.json).
- **귀가:** MA-01은 `46a775aa`에서 기존 TMAP 결과를 새 요청 없이 열었습니다. N-4는 같은 배포본에서 이름 표시가 부분이었고, `26496263`의 새 카카오 조회에서 양쪽 이름이 표시됐습니다. `6fddfb9d`의 MA-01은 TMAP 한도 소진으로 미실행입니다. [MA-01](../w72/public_46a775aa.md), [N-4](../w72/public_26496263.md), [미실행 근거](../w72/public_6fddfb9d.md).
- `16e439e7`에서 답변·출처, 챗봇에서 동행 모집글 이동, 귀가 결과를 동일 배포본으로 촬영한 화면과 모바일 버튼 클릭·가림 시험은 미확인입니다.

## 응답 시간

| 12/30 QA 기록(`6fddfb9d`) | 접수 | A06 결과 | QA 원자료의 소요 시간 | 브라우저 첫 글자·완료 |
| --- | --- | --- | --- | --- |
| AT-02a / AT-02b / AT-02c 축제 질문 | 모두 202 | 모두 `succeeded` | 4.4 / 4.3 / 4.3초 | 미확인 |
| B-9 귀가 요청 보류 | 202 | `succeeded`, 경로 요청 없음 | 5.0초 | 미확인 |

향후 같은 브라우저 시간 기준으로 질문 전송, 접수 202 수신, 첫 글자, 전체 답변 표시를 기록합니다. 귀가 결과 화면 전환 시각은 별도입니다. 연결 오류 시험에는 조회 중 오류 안내와 재시도 전후의 요청 ID를 남깁니다. 모두 미확인입니다. [축제 질문 원자료](../w72/runs/public_chat_6fddfb9d.json), [귀가 보류 원자료](../w72/runs/public_chat_6fddfb9d_2.json).

## 복구 화면과 로그

| 구분 | 식별자 | 끝 상태와 근거 |
| --- | --- | --- |
| 12/30 W72 F-1 | 시험 `6372128b-392e-4708-b89a-bd3064339bc1`, 운영 사건 ID 없음 | 감지 18:05:20.808420 → 재검증 18:05:28.808855 KST(8.000435초). 같은 시험 ID의 `completed`, `verified=true` 및 6/6 QA 화면 대조. [이벤트·종료 기록](../w72/runs/f1_full_6fddfb9d.json) |
| 12/29 QA F-1 강제 중단 | 시험 `97ffe455-72a0-4f1b-94d3-4fb23492c732` | `stopped`, `verified=false`, QA 목록에 완료 배지 없음. [화면 문구·API](../w72/runs/f1_history_71067913.json) |
| 12/29 사용자 제공 F-1 화면 | 시험 ID 미확인 | 감지부터 검증까지 화면 표시 8초. 같은 시험 ID의 로그 미확인. [원본](aws-f1-completed-user-20261229.png) |
| 12/29 사용자 제공 A-2-1 화면 | 사건 `inc_01MB0XJSN0JE7S25A0NF40JCHH` | 21:49:40 KST 감지, 감지부터 검증까지 화면 표시 20초. 동일 사건 ID의 서버 로그·종료 원시 시각·기록 탭 상세는 미확인. [원본](aws-a2-1-completed-user-20261229.png) |

[12/29 사용자 제공 기록 목록](aws-f1-history-user-20261229.png)에는 완주 2건과 강제 중단 1건이 보입니다. 캡처에는 시험 ID가 표시되지 않습니다.
