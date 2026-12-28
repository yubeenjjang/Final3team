# 3015ac1 원복 시험 수정본 확인

최신 yubeen 3015ac1에서 기존 worse_rejection 시험의 창 수가 3개에서 5개로, 평가 시점이 30초에서 50초로 바뀐 것을 확인했다. 안정화 20초 뒤 30초를 관측하도록 한 변경이다. 실제 모델·외부 공급원·공용 DB는 사용하지 않았다.

별도 복사본에 backend·Docs/Step 2/db·docker·.env.example를 추출하고 WSL Python 3.14와 일회용 DB·Redis에서 다음 선택 시험을 실행했다.

```bash
PYTHONPATH=backend python -m pytest backend/tests/healing/test_w49_w50_step2_execution.py -k rollback_before_validation -q --tb=short
```

## 원본 그대로의 결과

**준비 오류 2건·7건 선택 제외**. 최신 코드의 마이그레이션은 39개인데 ephemeral_postgres_urls fixture가 len(applied)==37을 기대해 본문 실행 전에 중단됐다. [원출력](Healing_3015ac1_원본준비_출력.txt).

## 준비 검사만 보정한 진단 실행

임시 복사본에서만 len(applied)==37을 현재 migration_files()의 파일 수와 같다는 검사로 바꿨다. 마이그레이션 파일이나 제품 정책·평가 시각·기대 원복 상태는 바꾸지 않았다. 저장소 제품 파일에도 반영하지 않았다.

같은 선택 시험 결과 **1 passed, 1 failed, 7 deselected, 1 warning in 4.89s**. time_limit_no_effect는 통과했지만 worse_rejection은 50초 관찰로 변경된 상태에서도 기대 rolled_back_worse와 달리 pending이었다. [대조 원출력](Healing_3015ac1_원복대조_출력.txt).

따라서 3015ac1에서 원복 실패가 해결됐다고 표시하지 않는다. 기존에 확인한 R2 차단 수 결측 입력과 정책 기대 정합성 확인, 그리고 준비 fixture의 마이그레이션 수 검사 수정이 필요하다. 이번 실행은 전체 통합 시험이 아니므로 앞선 116건 통과 수를 갱신하거나 합산하지 않는다.