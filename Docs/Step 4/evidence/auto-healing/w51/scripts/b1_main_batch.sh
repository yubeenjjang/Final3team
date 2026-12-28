#!/bin/bash
# W51 B0·B1 본 실행 12회(b1_trial.sh 사용, YB_DIR 필요). 같은 seed 안에서 B0/B1 순서를 번갈아 돌린다. 기록: runs/main_batch.log
cd "$(dirname "$0")"
i=0
for sc in unique_keys duplicate_keys; do
  for seed in 4801 4802 4803; do
    if [ $((i % 2)) -eq 0 ]; then arms="b0 b1"; else arms="b1 b0"; fi; i=$((i+1))
    for arm in $arms; do
      name=main_${arm}_${sc}_${seed}
      echo "$(date '+%H:%M:%S') 시작 $name" >> runs/main_batch.log
      ./b1_trial.sh $name $arm --fault internal_contention --fault-delay-s 0.5 --contention-capacity 4 --rps 8.8 \
        --scenario $sc --seed $seed --phase-s 60 --fault-s 480 --after-action-s 420 > runs/$name.console 2>&1
      echo "$(date '+%H:%M:%S') 끝 $name (종료코드 $?)" >> runs/main_batch.log
    done
  done
done
echo "$(date '+%H:%M:%S') 전체 끝" >> runs/main_batch.log
