#!/bin/bash
# 남은 5회 (12/16 21시대 재실행). 앞 2회와 같은 조건.
cd "$(dirname "$0")"
echo "{\"repo_commit\": \"$(git -C /Users/htk/orca/Final3team rev-parse --short HEAD)\", \"resumed_at\": \"$(date -u +%FT%TZ)\", \"note\": \"3회차 이후 잠자기로 중단, 남은 5회 재실행\"}" > runs/META2.json
echo "=== unique_keys 4803 $(date +%T)"; ./trial.sh b0_unique_keys_4803 --fault internal_delay --fault-delay-s 3.5 --rps 2 --phase-s 330 --scenario unique_keys --seed 4803
for seed in 4801 4802 4803; do
  echo "=== duplicate_keys $seed $(date +%T)"; ./trial.sh b0_duplicate_keys_$seed --fault internal_delay --fault-delay-s 3.5 --rps 2 --phase-s 330 --scenario duplicate_keys --seed $seed
done
echo "=== heavy $(date +%T)"; ./trial.sh b0_heavy_unique_4801 --fault internal_delay --fault-delay-s 4 --rps 4 --phase-s 330 --scenario unique_keys --seed 4801
echo "=== 끝 $(date +%T)"
