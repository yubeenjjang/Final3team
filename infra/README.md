# 인프라

- [로컬 실행 구성](../docker/README.md)은 `docker/`의 Compose와 시작 스크립트를 사용합니다.
- [배포 구성](deployment/README.md)은 AWS용 Compose 오버레이, Caddy, 배포 절차와 초기 시험 구성을 안내합니다.
- [CI/CD 운영 가이드](../Docs/3team/CI_CD_운영_및_수동설정_가이드.md)에서 GitHub Actions 실행 조건과 운영자 설정을 확인합니다.
- `database/`, `redis/`에는 디렉터리 표시용 파일만 있습니다. 스키마는 [SQL 마이그레이션](../Docs/Step%202/db/)에서, PostgreSQL·Redis 실행 설정은 [기본 Compose](../docker/compose/compose.yaml)에서 관리합니다.
