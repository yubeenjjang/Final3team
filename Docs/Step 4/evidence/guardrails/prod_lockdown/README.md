# 공개 서버 잠금 점검 (가드레일 설계서 부록 B.2, 2026-12-18)

**이게 뭔가:** 공개 서버에서 관리자 기능·시험 기능이 닫혀 있는지 보는 점검이다. 강사 보완 의견 ①("부록 B.2 점검표를 실제 배포 환경에서 확인")에 대한 기록이다.

**12/30 지금 배포본(`main` `800e7687`) HTTP 점검: PASS.** 16:00에 2·4·5번을 다시 봤다. 결과는 아래 `d23a0a07`과 같다(관리자 API 34개, 68건 모두 거절). 결과 파일은 `b2_lockdown_result_2026-12-30_public_800e7687.json`이다. 컨테이너 설정값(1·3·6번)은 이 배포본에서 아직 확인하지 않았다(R06).

**12/30 앞선 배포본(`main` `d23a0a07`) HTTP 점검: PASS.** 14:53에 2·4·5번을 다시 봤다. 결과는 아래 `5f4147cb`와 같다(관리자 API 34개, 68건 모두 거절). 결과 파일은 `b2_lockdown_result_2026-12-30_public_d23a0a07.json`이다. 컨테이너 설정값(1·3·6번)은 이 배포본에서 아직 확인하지 않았다(R06).

**12/30 앞선 배포본(`main` `5f4147cb`) HTTP 점검: PASS.** 12:18에 2·4·5번을 다시 봤다. 관리자 API 34개 × 비로그인·회원 68건이 모두 막혔고, 로그인 화면에 시연 안내나 채워진 칸이 없었으며, 복구 실험 경로는 닫혀 있었다. 결과 파일은 `b2_lockdown_result_2026-12-30_public_5f4147cb.json`이다. 컨테이너 설정값(1·3·6번)은 이 배포본에서 아직 확인하지 않았다(R06).

**12/29 배포본(`main` `ec14a149`) HTTP 점검: PASS.** 23:20에 2·4·5번을 다시 봤다. 관리자 API 34개를 비로그인과 일반 회원으로 불러 68건이 모두 막혔고, 로그인 화면에 시연 안내나 채워진 칸이 없었으며, 복구 실험 경로는 닫혀 있었다. 결과 파일은 `b2_lockdown_result_2026-12-29_public_ec14a149.json`이다. 배포 커밋은 GitHub Actions 배포 기록으로 확인했다. 컨테이너 설정값(1·3·6번)도 같은 날 밤 R06이 확인했고 기대값과 같다(`b2_container_env_2026-12-29_public_ec14a149_R06.txt`).

**12/29 배포본(`main` `71067913`, `rc-1229`) HTTP 점검: PASS.** 관리자 API가 34개로 하나 늘었고, 비로그인·회원 68건이 모두 막혔다. 결과 파일은 `b2_lockdown_result_2026-12-29_public_71067913.json`이다. 컨테이너 설정값(1·3·6번)도 같은 날 12:10에 R06이 확인했고 모두 기대값과 같다(`b2_container_env_2026-12-29_public_R06.txt`). 12/24에 받은 값 중 `ROUTE_MULTISOURCE_EXPERIMENT_ENABLED`와 `ADMIN_DEV_LOGIN_EMAIL`은 이번에 받지 않았다. 로그인 화면에 채워진 이메일이 없는 것은 HTTP 점검(2번)으로 확인했다.

**12/25 다시 배포한 공개 서버(`main` `9f10bed1`) HTTP 점검: PASS.** 2·4·5번 결과가 12/24와 같다. 결과 파일은 `b2_lockdown_result_2026-12-25_public_9f10bed1.json`이다. 배포 커밋은 R06 안내와 GitHub Actions 배포 기록으로 확인했다. 컨테이너 설정값(1·3·6번)은 다시 배포한 뒤 R06의 확인을 기다리고 있다.

**12/24 실제 공개 서버(AWS) HTTP 점검: PASS.** 결과 파일은 `b2_lockdown_result_2026-12-24_public_7b5af011.json`이다.

| B.2 | 점검 | 결과 |
|---|---|---|
| 2 | 관리자 로그인 화면 | 시연 안내 0개, 채워진 입력칸 0개 |
| 4 | 복구 실험 경로 | 비로그인 401, 관리자 403 `HEALING_LAB_DISABLED` |
| 5 | 관리자 API 33개 × 비로그인·회원 | 66건 모두 401/403, 응답에 DB 주소·예외 흔적 0건 |
| 1·3·6 | 컨테이너 설정값(`APP_ENV`, 시연 스위치, `AUTH_PROVIDER`) | **통과(R06 확인).** 8개 항목 중 7개는 기대한 값 그대로, `ROUTE_DEMO_SCENARIOS`는 `false` |

- 배포본은 R06이 `main` `7b5af011`이라고 알려 왔다. API 목록도 같은 커밋에서 뽑아 썼다. 배포 커밋 자체를 이 점검으로 증명한 것은 아니다.
- `ROUTE_DEMO_SCENARIOS=false`는 꺼진 상태다. 코드가 `true`일 때만 켠다. 빈 값·`false`·`true`를 넣어 비교하니 `prod`에서는 셋 다 시연 헤더를 무시했고, `local`에서는 `true`일 때만 적용했다.
- 설정값은 R06이 실행 중인 컨테이너에서 확인해 알려 준 내용이다. 받은 값은 `b2_container_env_2026-12-24_public_R06.txt`에 옮겨 적었다. R04가 서버 안을 직접 본 것은 아니다. `ROUTE_MULTISOURCE_EXPERIMENT_ENABLED`는 미설정이며, 코드는 이때 `false`로 본다.
- 기존 시험 회원과 관리자 계정으로 점검했다. 모델 호출은 없었고, 결과 파일에 주소와 계정은 없다.

로컬에서 미리 한 점검은 맨 아래에 있다.

아래는 12/18 기록이다. **그때는 공개 서버가 없었다.** 12/18 기준 배포 환경과 도메인은 정하지 않았다(AGENTS.md 7절). 그래서 이번 기록은 **공개 서버와 같은 설정으로 R04 컴퓨터에 따로 띄운 서비스**에서 잰 것이다. 실제 공개 서버 결과는 위 12/24 표에 있다.

## 어떻게 띄웠나
- 코드: `tk` `50169c8`(main `e518253`과 내용 같음)을 `git archive`로 꺼내 이미지 `nol-backend:prodcheck`·`nol-frontend:prodcheck`로 빌드했다.
- 구성: `docker/compose/compose.yaml`에서 컨테이너·프로젝트 이름만 `nolprod-*`로 바꾼 사본. db·redis·migrate·role-passwords·api·web만 띄웠다. 포트는 127.0.0.1만, 볼륨은 새로 만든 빈 볼륨(DB 마지막 적용 번호 040).
- 설정: 저장소의 `.env`는 쓰지 않았다. 점검 때만 쓴 일회용 값으로 `APP_ENV=prod`, `AUTH_PROVIDER=db`, `HEALING_LAB_ENABLED=false`, 시연 스위치(`ROUTE_DEMO_SCENARIOS`·`ONSITE_DEMO_FESTIVAL_IDS`) 비움, `ROUTE_PROVIDER=mock`·`ASSISTANT_PROVIDER=mock`(외부 API·모델 호출 0).
- 계정: 점검용 회원 1명은 가입 API로 만들었다. 관리자는 가입 뒤 DB에서 역할만 `admin`으로 바꿨다.

## 결과

| B.2 | 점검 | 방법 | 결과 |
|---|---|---|---|
| 1 | api·web의 `APP_ENV` | `docker exec … printenv` (`b2_container_env_2026-12-18.txt`) | 둘 다 `prod`. api `AUTH_PROVIDER=db` |
| 2 | 관리자 로그인 화면 | `GET /admin/login` HTML에서 "로컬 시연"·시연 아이디·비밀번호 찾기 | 0개. **대조:** 같은 화면을 `APP_ENV=local`로 잠깐 바꾸면 3개 모두 나왔고, 다시 `prod`로 되돌리면 0개 |
| 3 | 시연 스위치 | 컨테이너 설정값 + 단위 시험 | 설정값 비어 있음. prod에서는 스위치를 켜도 무시되는 것을 시험으로 확인(`backend/tests/security/test_prod_demo_switches.py` 2건, 현장 시연 축제는 기존 `test_onsite_glow`·`test_onsite_bingo`) |
| 4 | 복구 실험 경로 | `GET /api/v1/admin/operations/runs` | 비로그인 401 `UNAUTHORIZED`, 관리자 403 `HEALING_LAB_DISABLED` |
| 5 | 관리자 API 권한 | 서버의 `/openapi.json`에 있는 `/api/v1/admin` 경로 33개 × 비로그인·회원 = 66건 | 모두 401/403, 응답에 DB 주소·예외 흔적 0건 |

전체 판정 `PASS`(`b2_lockdown_result_2026-12-18.json`). 경로 수가 12/17 SEC-09의 27개보다 많은 것은 그 뒤 main에 관리자 경로가 늘었기 때문이다.

## 다시 재는 법 (공개 서버에서)

**1. 서버 안의 설정값 (서버 접속 권한이 있는 R06).** 비밀값은 출력하지 않는다.
```bash
docker exec nol-api python -c 'import os; [print("api", k, os.getenv(k) or "(비어 있음)") for k in ("APP_ENV","AUTH_PROVIDER","HEALING_LAB_ENABLED","ROUTE_DEMO_SCENARIOS","ONSITE_DEMO_FESTIVAL_IDS","ROUTE_MULTISOURCE_EXPERIMENT_ENABLED")]'
docker exec nol-web node -e 'console.log("web APP_ENV", process.env.APP_ENV || "(비어 있음)"); console.log("web ADMIN_DEV_LOGIN_EMAIL", process.env.ADMIN_DEV_LOGIN_EMAIL ? "값 있음" : "(비어 있음)")'
```
기대 결과는 api·web의 `APP_ENV`가 `prod`, `AUTH_PROVIDER`가 `db`, `HEALING_LAB_ENABLED`·`ROUTE_DEMO_SCENARIOS`·`ROUTE_MULTISOURCE_EXPERIMENT_ENABLED`가 `false`나 빈 값, 나머지는 빈 값이다. **`APP_ENV`가 `production`이어도 2번 점검은 통과하므로 이 단계를 건너뛰면 안 된다**(12/24 확인, 아래).

**2. HTTP 점검 (시험 회원과 관리자 계정이 있는 사람).**
```bash
python backend/tests/security/prod_lockdown_check.py --api <API 주소> --web <화면 주소> \
  --member-email <시험 회원> --member-password-env MEMBER_PW \
  --admin-email <관리자> --admin-password-env ADMIN_PW > result.json
```
- 비밀번호는 환경 변수로만 넘긴다. 결과에는 토큰·비밀번호·서버 주소가 나오지 않는다.
- 공개 서버는 `https` 주소만 받는다. 화면 주소만 공개돼 있으면 `--api`에도 화면 주소를 넣는다.
- "API 문서를 받지 못했습니다"가 나오면 **배포한 커밋**의 이미지에서 API 목록을 뽑아 `--openapi-file openapi.json`으로 넘긴다.
  ```bash
  docker exec nol-api python -c 'import json; from api.main import app; print(json.dumps(app.openapi()))' > openapi.json
  ```
- 요청은 모두 72건이다(관리자 API 33개 × 2역할 66건, 로그인 2건, 화면·API 문서·복구 실험 확인 4건). 로그인 때 갱신 토큰 기록이 2건 생긴다. 읽기 API를 먼저 보고, 막히지 않은 것이 있으면 쓰기 API는 부르지 않고 `FAIL`로 끝낸다. 쓰기 API 자체가 뚫려 있으면 그 요청 하나는 실행될 수 있다.

## 함께 찾은 것
- compose의 `AUTH_PROVIDER` 기본값이 `mock`이다. 공개 서버는 `.env`에 `AUTH_PROVIDER=db`를 꼭 넣어야 한다. B.2에 6번 줄로 더했다.

## 12/24 사전 점검 (배포본과 같은 코드, 로컬)

실제 공개 서버를 점검한 결과가 아니다. 12/23 AWS에 배포된 것으로 기록된 `main` `4b8bbff6`과 이번에 빌드한 `tk` `b09ce293`은 `backend`(시험 제외)·`frontend`·`docker`·`infra` 내용이 같다. 12/18과 같은 방법으로 로컬에 따로 띄웠고(DB 마지막 적용 번호 041), 외부 API와 모델은 부르지 않았다. 실제 배포에 쓰인 설정값과 앞단 구성은 확인하지 못했다.

| 상황 | 결과 |
|---|---|
| `APP_ENV=prod`, API 주소로 직접 | **PASS.** 관리자 API 33개 × 2역할 66건 모두 401/403(`b2_lockdown_result_2026-12-24_local_4b8bbff6.json`) |
| `APP_ENV=prod`, 화면 주소만 공개된 경우 | API 문서가 404라 멈춤. `--openapi-file`을 주면 PASS |
| `APP_ENV=production` | **PASS로 나온다.** HTTP 점검으로는 `prod`와 구분되지 않는다. 설정값을 따로 확인해야 한다 |
| `APP_ENV=local` | FAIL. 관리자 로그인 화면의 시연 안내와 채워진 아이디·비밀번호를 잡아냄 |

`prod` 점검 전후로 DB 전체 테이블의 행 수를 비교하니 로그인으로 생긴 갱신 토큰만 늘었다.
