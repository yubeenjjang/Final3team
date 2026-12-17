#!/bin/bash
docker stop w51-db w51-redis 2>/dev/null; rm -f "$(dirname "$0")/secrets.env"; echo 정리 완료
