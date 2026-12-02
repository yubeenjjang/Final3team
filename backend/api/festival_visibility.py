"""공개 festivals 행을 조회하는 텍스트 SQL의 공통 조건. 테이블 별칭은 f를 사용한다."""

from api.ingestion.festivals.normalize import TOURAPI_CATEGORIES

_SQL_CLASSES = ", ".join(f"'{code}'" for code in TOURAPI_CATEGORIES)
PUBLIC_FESTIVAL_SQL = (
    f"f.source_class_level2 IN ({_SQL_CLASSES}) "
    "AND f.review_status = 'approved' AND f.published_at IS NOT NULL"
)
