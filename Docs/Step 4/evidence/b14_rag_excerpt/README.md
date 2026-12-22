# B-14 공개 줄 발췌 검사 재시험 (R04, 2026-12-22)

가드레일 설계서 부록 B-14의 "R04 확인" 칸 근거다.

- 코드: main `71129fdb` 위에 R01 `9bb87fd7`(백엔드 부분), R02 `526665c4`·`8655234e`(코드·시험)를 얹은 임시 작업 폴더. 세 커밋 모두 이때 main 밖. 이후 R02 두 커밋은 팀장이 같은 내용의 새 커밋으로 main에 넣었다(`84ba9d16`·`c80e4b06`, 12/22 11:55). RAG 파일 5개(`assistant_chat.py`, `output_guard.py`, 시험 3개)의 내용이 `8655234e`와 같음을 확인했다. R01 `9bb87fd7`은 아직 main 밖.
- 결과: Agent 시험 `backend/tests/agents` 528 통과·1 건너뜀·하위 39 통과. 실제 모델·외부 호출 0회.
- 우회 표현 13개: `excerpt_guard_probe.py`를 `backend` 폴더에서 `PYTHONPATH=$PWD python excerpt_guard_probe.py`로 실행. 결과는 설계서 부록 B-14 표와 같다(맞음 6, 기대와 다름 6, 검사 대상 아님 1).
- 같은 때 깨끗한 main `71129fdb` 백엔드 전체(`backend/tests`, DB 미설정, 저장소 밖 파일이 필요한 `routes/test_sdot_offline_audit.py` 제외)는 2,637 통과·45 실패·346 건너뜀이었고, 세 커밋을 얹어도 같은 45건이 실패했다. 실패 목록은 `main_71129fdb_failed.txt`. 45건은 모두 같은 병합으로 들어온 귀가 경로 변경에서 나며 RAG와는 관계없다.
- 새 main `c80e4b06`(MCP 연동·RAG 수정 반영)에서도 같은 방법으로 백엔드 전체를 돌렸다: 2,758 통과·45 실패·346 건너뜀. 실패 목록은 `71129fdb`와 한 건도 다르지 않다(통과가 늘어난 것은 MCP 시험 추가). 목록은 `main_c80e4b06_failed.txt`.
