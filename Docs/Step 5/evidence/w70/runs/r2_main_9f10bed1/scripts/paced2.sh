#!/bin/zsh
# 최근 60초 로그인 수가 3 이하일 때 다음 시험을 시작한다. 429가 나온 시험은 60초 뒤 한 번 더 돌린다.
O=$1; shift; export W128_OUTDIR=$O; cd ~/tmp/w128
cnt(){ docker logs --since $1 nolw128-api 2>&1 | grep -c "auth/login HTTP/1.1\" $2"; }
one(){ until [ $(cnt 60s '') -le 3 ]; do sleep 2; done; b=$(date -u +%Y-%m-%dT%H:%M:%SZ); s=$(date +%s); zsh run_test.sh $1 > $O/$1.out 2>&1; n=$(cnt $b 429); echo "$1 $(( $(date +%s)-s ))초 로그인=$(cnt $b '') 429=$n $(tail -1 $O/$1.out | cut -c1-110)"; [ $n -eq 0 ]; }
for t in "$@"; do one $t || { sleep 60; echo -n "재실행 "; one $t; }; done; echo 완료
