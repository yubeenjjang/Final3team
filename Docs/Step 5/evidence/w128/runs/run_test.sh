#!/bin/zsh
# 사용: ~/tmp/w128/run_test.sh rec_tc_02   (오르카 터미널에서 진행 상황을 그대로 보여 준다)
name=$1
cd ~/tmp/w128/wt/frontend || exit 1
source ~/tmp/w128/accounts.secrets
cp ~/tmp/w128/$name.mjs ./w128_$name.tmp.mjs
W128_PW=$W128_PW W128_HEADED=1 W128_OUT=$HOME/tmp/w128/runs \
W128_CHROME="$HOME/Library/Caches/ms-playwright/chromium-1259/chrome-mac-arm64/Google Chrome for Testing.app/Contents/MacOS/Google Chrome for Testing" \
node ./w128_$name.tmp.mjs 2>&1 | tee ~/tmp/w128/runs/$name.log
rm -f ./w128_$name.tmp.mjs
