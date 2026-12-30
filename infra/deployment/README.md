# 배포 구성

| 파일 | 용도 |
| --- | --- |
| [기본 Compose](../../docker/compose/compose.yaml) | 로컬과 AWS 배포가 공유하는 서비스 정의 |
| [AWS 오버레이](compose.aws.yaml) · [HTTPS 오버레이](compose.aws.https.yaml) | AWS 서비스 설정 및 Caddy HTTPS 구성 |
| [시험 워커 오버레이](../../docker/compose/compose.worker-trial.yaml) | 운영 서비스와 분리된 Auto-Healing 시험용 제어 API·워커·PostgreSQL·Redis |
| [CI](../../.github/workflows/ci.yml) · [CD](../../.github/workflows/cd.yml) | PR·브랜치 조건에 따른 검사, 운영자가 수동으로 시작하는 AWS SSM 배포 |
| [초기 Compose](compose.yaml) · [W64 기동 기록](W64-STARTUP.md) · [W65 계획](W65-AWS-PLAN.md) | 초기 백엔드 기동 구성과 당시의 계획·검증 배경 |

개발자는 [로컬 실행 가이드](../../Docs/RUN-LOCAL.md)를 사용합니다. AWS 배포 권한, CI 성공 커밋 확인 및 배포 절차는 [CI/CD 운영 가이드](../../Docs/3team/CI_CD_운영_및_수동설정_가이드.md)와 [AWS 런북](W65-AWS-RUNBOOK.md)을 참고하세요.

AWS 배포와 격리 F-1 시연 실행 이력은 [W70 검증 기록](../../Docs/Step%205/evidence/w70/README.md)에 있습니다. F-1 운영 워커 경로의 기본 플래그는 꺼져 있으며, AWS 시연 기록은 별도 시험 서비스에 해당합니다. 이후 공개 서버 시험 범위는 [통합 테스트 결과](../../Docs/Step%205/놀다가_통합_테스트_결과서.md)에서 커밋별로 확인합니다.
