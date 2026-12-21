"""축제 현장 응원봉 모드(A90): 서버 시각과 축제 색 팔레트.

모든 기기가 같은 서버 시각으로 박자 번호(floor(server_ms / beat_ms))를 계산하므로
서버는 상태를 저장하지 않는다. 같은 축제는 항상 같은 팔레트를 받는다.
"""
import zlib

# 숨쉬기 한 번(밝아졌다 어두워짐)이 3초. 깜빡임이 아니라 천천히 변해 광과민성 기준(초당 3회 미만)보다 한참 느리다.
# 색은 화면에서 박자 60번(약 3분)마다 한 번만 바꾼다(frontend glow/beat.ts COLOR_HOLD_BEATS).
BEAT_MS = 3000
MIN_BEAT_MS = 400

PALETTES: tuple[tuple[str, ...], ...] = (
    ("#FFB547", "#FF6F91", "#7AA7FF", "#5EE0B5"),
    ("#FF7A4D", "#FFD166", "#06D6A0", "#118AB2"),
    ("#C77DFF", "#7B2CBF", "#F72585", "#4CC9F0"),
    ("#F94144", "#F9C74F", "#90BE6D", "#577590"),
    ("#00F5D4", "#00BBF9", "#FEE440", "#F15BB5"),
)


def palette_for(festival_id: str) -> list[str]:
    # Python hash()는 실행마다 바뀌므로 고정된 crc32를 쓴다.
    return list(PALETTES[zlib.crc32(festival_id.encode()) % len(PALETTES)])
