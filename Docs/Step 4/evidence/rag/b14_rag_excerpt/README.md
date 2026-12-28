# B-14 공개 줄 발췌 검사 재시험 (R04, 2026-12-22)

가드레일 설계서 부록 B-14의 "R04 확인" 칸 근거다.

- 코드: main `71129fdb` 위에 R01 `9bb87fd7`(백엔드 부분), R02 `526665c4`·`8655234e`(코드·시험)를 얹은 임시 작업 폴더. 세 커밋 모두 이때 main 밖. 이후 R02 두 커밋은 팀장이 같은 내용의 새 커밋으로 main에 넣었다(`84ba9d16`·`c80e4b06`, 12/22 11:55). RAG 파일 5개(`assistant_chat.py`, `output_guard.py`, 시험 3개)의 내용이 `8655234e`와 같음을 확인했다. R01 `9bb87fd7`은 아직 main 밖.
- 결과: Agent 시험 `backend/tests/agents` 528 통과·1 건너뜀·하위 39 통과. 실제 모델·외부 호출 0회.
- 우회 표현 13개: `excerpt_guard_probe.py`를 `backend` 폴더에서 `PYTHONPATH=$PWD python excerpt_guard_probe.py`로 실행. 결과는 설계서 부록 B-14 표와 같다(맞음 6, 기대와 다름 6, 검사 대상 아님 1).
- 같은 때 깨끗한 main `71129fdb` 백엔드 전체(`backend/tests`, DB 미설정, 저장소 밖 파일이 필요한 `routes/test_sdot_offline_audit.py` 제외)는 2,637 통과·45 실패·346 건너뜀이었고, 세 커밋을 얹어도 같은 45건이 실패했다. 실패 목록은 `main_71129fdb_failed.txt`. 45건은 모두 같은 병합으로 들어온 귀가 경로 변경에서 나며 RAG와는 관계없다.
- 새 main `c80e4b06`(MCP 연동·RAG 수정 반영)에서도 같은 방법으로 백엔드 전체를 돌렸다: 2,758 통과·45 실패·346 건너뜀. 실패 목록은 `71129fdb`와 한 건도 다르지 않다(통과가 늘어난 것은 MCP 시험 추가). 목록은 `main_c80e4b06_failed.txt`.
- 12/22 오후 R01 공개 문구 보완(`yejin` `48bda8ab`, main `c80e4b06` 반영된 브랜치): manifest 5개 문서 110절 중 85절에 `public_text`가 있다(11/24·15/17·20/21·22/26·17/22). 85개를 main의 `excerpt_allowed`에 그대로 넣으면 보류 0, `http` 링크 0, 작성 메모·확인 필요 표현 0, 길이 24~178자. 같은 브랜치 Agent 시험 605 통과·1 건너뜀. 결과 `yejin_48bda8ab_public_text_guard.json`. 실제 DB 적재·검색은 R01 로컬 DB에서만 했고 R04는 아직 적재해 보지 않았다.
- 12/22 14:44 R01 추가 보완(`yejin` `d4260155`): 남은 절 중 20절을 보완 PDF 4개(K01~K04)에 담아 manifest가 9개 문서·공개 문구 105개가 됐다. 105개를 main의 `excerpt_allowed`에 넣으면 보류 0, 링크 0, 작성 메모 0(`yejin_d4260155_public_text_guard.json`). 같은 커밋에서 Agent 시험 605 통과·1 건너뜀.
- **적재기 차이 재현 (R02 `dayoung` `a372359d` 기록 확인).** 같은 PDF·manifest(`yejin` `48bda8ab`)를 main `c5570a63`의 PDF 적재기와 R01 `9bb87fd7` 적재기로 각각 적재 준비(`prepare`) 단계까지만 돌렸다. DB 적재·임베딩·외부 호출 0회. 스크립트 `loader_compare.py`, 결과 `loader_compare_48bda8ab.json`.

  | 적재기 | 청크 | 교체되는 기존 승인 절 | 공개 문구가 없는 절의 청크 | 공개 문구보다 훨씬 긴 청크(PDF 절 본문) |
  |---|---:|---:|---:|---:|
  | main `c5570a63` (`9bb87fd7` 없음) | 102 | 24 | 18 | 81 |
  | `9bb87fd7` | 85 | 0 | 0 | 0 |

  R02 기록의 102청크·교체 24절 / 85청크·교체 0절과 같다. main 적재기는 `public_text`를 보지 않고 PDF 절 본문을 그대로 청크로 만들어, R01이 출처 부족으로 보류한 18절과 본문 전체가 들어간다. 따라서 **새 manifest·보완 PDF만 main에 들어가고 `9bb87fd7` 적재기 변경이 빠지면 B-14가 되돌아간다.** 병합 때 둘을 함께 넣어야 하고, 병합 뒤 main 적재기로 다시 준비해 청크 수가 공개 문구 수와 같고 교체 0인지 확인한다. 재현: `backend` 폴더에서 `PYTHONPATH=$PWD python loader_compare.py <main 적재기> <9bb87fd7 적재기> <pending 폴더> <출력.json>`(pypdf 필요).
- **12/22 15:47 main `e4868333` 재확인.** R01 적재기 `9bb87fd7`과 보완 문서(K01~K05, manifest)가 함께 main에 들어왔다. main 적재기로 main의 PDF 자료를 적재 준비(`prepare`)만 돌린 결과: 10개 문서, **108청크 = 공개 문구 108개**, 교체되는 기존 승인 절 0, 공개 문구가 없는 절의 청크 0. 공개 문구 108개를 출력 검사에 넣어 보류 0, 링크 0(`main_e4868333_loader.json`). 위 표의 "manifest만 먼저 들어가는" 위험은 생기지 않았다. 같은 main의 DB 없는 백엔드 전체는 2,803 통과·45 실패·346 건너뜀, 실패 목록은 `c80e4b06`과 같다(`main_e4868333_failed.txt`).
