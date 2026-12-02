"""실험 표본 ID 목록의 공통 입력 형식."""

from pathlib import Path


def read_ids_file(path: Path) -> list[str]:
    """빈 줄과 # 뒤 주석을 빼고, 중복 ID는 처음 나온 순서로 한 번만 읽는다."""
    ids = (line.partition("#")[0].strip() for line in path.read_text(encoding="utf-8-sig").splitlines())
    return list(dict.fromkeys(festival_id for festival_id in ids if festival_id))
