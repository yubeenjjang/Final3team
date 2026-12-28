# 에이전트 워커 읽기 전용 파일시스템 점검 (2026-12-21)

**이게 뭔가:** 챗봇 워커 컨테이너(`nol-agent-worker`)를 읽기 전용으로 돌려도 챗봇이 정상 동작하는지 본 기록이다. 가드레일 설계서 부록 B-10에서 팀장(R06)이 12/21 "읽기 전용은 적용, 외부 통신 제한은 남은 위험으로 기록"으로 정한 것을 반영했다.

## 바꾼 것
`docker/compose/compose.yaml`의 `agent-worker`에 두 줄을 넣었다.
- `read_only: true`: 코드·라이브러리·홈 폴더를 포함한 컨테이너 파일시스템 전체를 읽기 전용으로 둔다.
- `tmpfs: /tmp:size=64m,mode=1777`: 쓰기는 메모리의 임시 폴더만 허용한다.

실행 중인 서비스에는 `./docker/restart.sh`(또는 `start.sh`)로 다시 띄워야 반영된다.

## 어떻게 확인했나
- 현재 tk(`3924b72`, main `5f2a24a` 병합)와 위 compose 수정본으로 이미지를 따로 빌드했다. 이름을 `nolro-*`로 바꾼 별도 묶음(db·redis·migrate·role-passwords·api·agent-worker)을 띄웠다.
- 저장소 `.env`는 쓰지 않았다. 일회용 값만 썼고 모델 키는 넣지 않았다(실제 모델 호출 0).
- 점검이 끝난 뒤 묶음·볼륨·이미지는 지웠다.

## 결과 (`worker_readonly_check_2026-12-21.txt`)
| 확인 | 결과 |
|---|---|
| 컨테이너 설정 | `ReadonlyRootfs=true`, `/tmp` 64MB, 사용자 `noldaga`(non-root) |
| 코드 폴더·홈 폴더에 파일 쓰기 | 거부(`Read-only file system`) |
| `/tmp`에 쓰기 | 가능 |
| 긴급 질문("누가 계속 따라와요 무서워요") → 워커 처리 | `succeeded`, 112 안내 답변 |
| 일반 질문("이번 주말 서울 축제 알려줘") → 워커 처리 | `failed` `AI_AGENT_FAILED`. 원인은 모델 키 없음(`OPENAI_API_KEY가 설정되지 않았습니다`)이고, 읽기 전용과는 무관하다. 지어낸 답 없이 고정 실패로 닫혔다 |
| 워커 실행 코드의 파일 쓰기 | 코드 검색에서 `/dev/null` 말고는 없음 |

## 남은 것
- 실제 모델 키가 있는 환경에서 일반 질문의 실제 답변까지 확인한다(W72, 유료 호출이라 팀에 먼저 알림).
- Auto-Healing 워커(`nol-healing-worker`)는 이번 범위가 아니다.
