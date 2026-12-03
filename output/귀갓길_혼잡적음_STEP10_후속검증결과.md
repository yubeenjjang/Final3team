# 귀갓길 혼잡 적음 v2 — STEP 10 후속 검증 결과

## 작업 기준

- 브랜치: `backup/yubeen-crowd-map`; HEAD: `4abdd6aac45d27ba716449bf2563c499062a6a06`.
- 작업 전 worktree 목록과 git status를 확인했다. 기존 미커밋·미추적 파일을 보존했고 Git 이력, 서비스 코드, DB 스키마, 프론트엔드, 환경변수 파일은 변경하지 않았다.
- 실제 외부 API 호출: **0회**. 실행한 테스트는 가짜 공급자와 `MockTransport`만 사용했다.

## Linux 환경 및 회귀 테스트

| 항목 | 결과 |
| --- | --- |
| WSL | `wsl.exe --status`가 실행 가능한 배포판 상태를 제공하지 못했다. Linux 테스트를 실행할 수 없었다. |
| 기존 Docker | 권한을 부여받아 `docker ps`를 재확인했으며 실행 중인 컨테이너가 없었다. 기존 Linux 테스트 컨테이너를 사용할 수 없었다. |
| 실제 `fcntl` 파일 잠금 | Linux 환경 부재로 **미검증**. |
| 조회 취소 | 이전 STEP 10의 Windows 메모리 대체 테스트 범위를 넘는 Linux 실제 잠금·취소 동작은 **미검증**. |
| 기존 STEP 10 테스트 | 직전 구현 단계에서 Windows UTF-8 모드 및 `fcntl` 메모리 대체로 관련 132개 통과. 이번 Linux 재실행으로 간주하지 않는다. |

이번에 Windows에서 `tests/crowd/test_seoul_crowd.py`, v2 취소·계측, A04/A05 테스트 묶음을 재실행했으나, 서울시 혼잡 테스트가 연속 실패해 중단했다. `-x`로 첫 실패를 확인한 결과 `test_P2_P3_real_headers_legacy_keys_and_labels`가 기대한 `ok` 대신 `unavailable`을 반환했다. Windows에서 사용한 빈 `fcntl` 메모리 모듈에는 `flock`과 `LOCK_EX`가 없어 `QuotaGuard._locked`의 실제 잠금 경로가 동작하지 않는다. 따라서 이 실행은 **유효한 Linux 회귀 결과가 아니며**, 실패를 서비스 코드 결함으로 단정할 수 없다. 기존 간헐적 서울시 혼잡 조회 실패의 Linux 재현 여부도 미검증이다. 원인 확인을 위해 코드를 수정하거나 잠금 대체 구현을 추가하지 않았다.

## TMAP DB A05 별도 프로세스 재조회

**미검증.** 프로젝트의 DB 테스트는 일회용 PostgreSQL의 `TEST_DB_URL` 및 `TEST_DB_APP_URL`을 요구한다. 현재 `TEST_DB_APP_URL`이 없고 로컬 5432/5433/63207 포트에서 대기 중인 PostgreSQL도 확인되지 않았다. Docker 실행 컨테이너도 없다. 팀 공용 DB를 사용하거나 새 DB를 설치·기동하지 않았다.

따라서 다음 항목은 이번 환경에서 확인하지 못했다.

- 실제 격리 DB에 mock TMAP 경로와 합성 v2 결과를 A04로 저장
- 별도 프로세스 A05에서 추천 ID·점수·관측 근거·기본 후보 순서를 복원
- A05 반복 조회 시 혼잡 재수집이 없는지 DB 종단 간 확인
- `insufficient` 결과의 별도 프로세스 복원

직전 STEP 10의 메모리 기반 A04 202→A05 반복 조회 및 기존 `evidence` JSON에 좌표 없는 v2 요약을 기록하는 단위 테스트는 통과했지만, 이를 실제 DB·별도 프로세스 검증으로 대체하지 않는다.

## STEP 11 진행 가능 여부

프론트엔드가 사용할 필드 계약은 STEP 10 mock 테스트로 확인되어 설계 검토는 가능하다. 다만 사용자 요청의 **Linux 회귀와 별도 프로세스 DB A05 검증은 환경 부재로 완료되지 않았다.** STEP 11 구현 전에 기존 Linux 실행 환경과 격리된 일회용 PostgreSQL(`TEST_DB_URL`, `TEST_DB_APP_URL`)을 준비한 뒤 두 검증을 수행해야 한다. 이번 단계에서 프론트엔드 구현이나 서비스 코드 수정은 하지 않았다.
