#!/bin/zsh
# 로그인 제한(IP당 1분)에 걸리지 않게 시험을 약 65초 간격으로 시작한다
O=~/tmp/w70/runs/s2s7; export W128_OUTDIR=$O; cd ~/tmp/w128
sleep 45
for t in "$@"; do
  s=$(date +%s); f=$(( $(docker logs --since 1h nolw128-api 2>&1 | grep -c 'auth/login HTTP/1.1" 429') ))
  zsh run_test.sh $t > $O/$t.out 2>&1
  n=$(( $(docker logs --since 1h nolw128-api 2>&1 | grep -c 'auth/login HTTP/1.1" 429') - f ))
  echo "$t $(( $(date +%s)-s ))초 429=$n $(tail -1 $O/$t.out | cut -c1-120)"
  r=$(( 65 - ($(date +%s)-s) )); [ $r -gt 0 ] && sleep $r
done
echo 완료
