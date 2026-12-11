from pydantic import BaseModel


class GlowResponse(BaseModel):
    festival_id: str
    onsite_available: bool
    server_now_ms: int
    beat_ms: int
    palette: list[str]
    is_mock: bool = False
