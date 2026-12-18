# 공개 서버 잠금 점검 (가드레일 설계서 부록 B.2, 2026-12-18)

**이게 뭔가:** 공개 서버에서 관리자 기능·시험 기능이 닫혀 있는지 보는 점검이다. 강사 보완 의견 ①("부록 B.2 점검표를 실제 배포 환경에서 확인")에 대한 기록이다.

**아직 공개 서버가 없다.** 12/18 기준 배포 환경과 도메인은 정하지 않았다(AGENTS.md 7절). 그래서 이번 기록은 **공개 서버와 같은 설정으로 R04 컴퓨터에 따로 띄운 서비스**에서 잰 것이다. 실제 공개 서버 결과는 배포 직후 같은 스크립트로 다시 재서 이 폴더에 더한다(예정).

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
```bash
python backend/tests/security/prod_lockdown_check.py --api <API 주소> --web <화면 주소> \
  --member-email <시험 회원> --member-password-env MEMBER_PW \
  --admin-email <관리자> --admin-password-env ADMIN_PW > result.json
```
비밀번호는 환경 변수로만 넘기고, 결과에는 토큰·비밀번호가 나오지 않는다. B.2-1·3은 서버에서 `docker exec nol-api printenv APP_ENV`처럼 따로 확인한다.

## 함께 찾은 것
- compose의 `AUTH_PROVIDER` 기본값이 `mock`이다. 공개 서버는 `.env`에 `AUTH_PROVIDER=db`를 꼭 넣어야 한다. B.2에 6번 줄로 더했다.
