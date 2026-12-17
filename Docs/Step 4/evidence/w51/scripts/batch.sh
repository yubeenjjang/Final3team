#!/bin/bash
# W51 B0 기준선: 고유/반복 경로 × seed 4801~4803 (내부 지연 3.5초, 초당 2건, 단계 330초) + 강한 과부하 1회
cd "$(dirname "$0")"
R=/Users/htk/orca/Final3team
{ echo "{\"repo_commit\": \"$(git -C $R rev-parse --short HEAD)\", \"dirty_tracked\": $(git -C $R diff --quiet HEAD && echo false || echo true),"
  echo " \"started_at\": \"$(date -u +%FT%TZ)\", \"detection_threshold_ms\": 3000, \"host\": \"local-mac\"}"; } > runs/META.json
for scen in unique_keys duplicate_keys; do for seed in 4801 4802 4803; do
  echo "=== $scen $seed $(date +%T)"; ./trial.sh b0_${scen}_${seed} --fault internal_delay --fault-delay-s 3.5 --rps 2 --phase-s 330 --scenario $scen --seed $seed
done; done
echo "=== heavy $(date +%T)"; ./trial.sh b0_heavy_unique_4801 --fault internal_delay --fault-delay-s 4 --rps 4 --phase-s 330 --scenario unique_keys --seed 4801
echo "=== 끝 $(date +%T)"
