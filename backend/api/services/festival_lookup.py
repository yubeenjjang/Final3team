from api.mocks.store import get_public_mock_festival, public_mock_festivals
from api.routers.festivals.catalog import uses_festival_db
from api.schemas.festivals import FestivalDetail
from api.services import festival_store


async def public_festival_names() -> list[tuple[str, str]]:
    if uses_festival_db():
        return await festival_store.public_festival_names()
    return [(festival.festival_id, festival.name) for festival in public_mock_festivals()]


async def find_festival(festival_id: str) -> FestivalDetail | None:
    if uses_festival_db():
        return await festival_store.get_festival(festival_id)
    return get_public_mock_festival(festival_id)
