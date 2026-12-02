"""탈퇴 기록 — DB 백업과 따로 보관해 복원 뒤 탈퇴 계정을 다시 정리한다 (DB 설계서 7-0 ⑥).

한 줄에 `{"user_id": "...", "deleted_at": "..."}`만 적는다(이메일·닉네임 등 개인정보 없음).
위치는 `WITHDRAWAL_LOG_PATH`이며 DB 볼륨·DB 백업과 다른 곳이어야 한다.
"""
import json
import logging
import os
import threading
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone
from pathlib import Path
from collections.abc import Iterator
from uuid import UUID

if os.name == "nt":
    import msvcrt
else:
    import fcntl

_logger = logging.getLogger(__name__)
DEFAULT_KEEP_DAYS = 8  # DB 백업 7일보다 하루 길게
_PROCESS_LOCKS: dict[str, threading.Lock] = {}
_PROCESS_LOCKS_GUARD = threading.Lock()


def log_path() -> Path:
    configured = os.environ.get("WITHDRAWAL_LOG_PATH", "").strip()
    if configured:
        return Path(configured)
    state = os.environ.get("XDG_STATE_HOME") or str(Path.home() / ".local" / "state")
    return Path(state) / "noldaga" / "withdrawals.jsonl"


def keep_days() -> int:
    try:
        return max(1, int(os.environ.get("WITHDRAWAL_LOG_KEEP_DAYS", DEFAULT_KEEP_DAYS)))
    except ValueError:
        return DEFAULT_KEEP_DAYS


@contextmanager
def _file_lock(path: Path, *, exclusive: bool = True) -> Iterator[None]:
    """Sidecar 잠금 파일로 스레드와 프로세스 간 기록 접근을 직렬화한다."""
    lock_path = path.with_name(f"{path.name}.lock")
    key = os.path.normcase(str(lock_path.resolve()))
    with _PROCESS_LOCKS_GUARD:
        process_lock = _PROCESS_LOCKS.setdefault(key, threading.Lock())

    with process_lock:
        with lock_path.open("a+b") as handle:
            if os.name == "nt":
                # 잠글 바이트가 없으면 1바이트를 만든 뒤 첫 바이트를 잠근다.
                handle.seek(0, os.SEEK_END)
                if handle.tell() == 0:
                    handle.write(b"\0")
                    handle.flush()
                handle.seek(0)
                msvcrt.locking(handle.fileno(), msvcrt.LK_LOCK, 1)
                try:
                    yield
                finally:
                    handle.seek(0)
                    msvcrt.locking(handle.fileno(), msvcrt.LK_UNLCK, 1)
            else:
                mode = fcntl.LOCK_EX if exclusive else fcntl.LOCK_SH
                fcntl.flock(handle, mode)
                try:
                    yield
                finally:
                    fcntl.flock(handle, fcntl.LOCK_UN)


def append(user_id: UUID, deleted_at: datetime) -> bool:
    """커밋된 탈퇴를 한 줄 추가한다. 실패해도 탈퇴는 유지되므로 오류를 기록하고 False를 돌려준다."""
    path = log_path()
    line = json.dumps({"user_id": str(user_id), "deleted_at": deleted_at.astimezone(timezone.utc).isoformat()})
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        with _file_lock(path):
            with path.open("a", encoding="utf-8") as handle:
                handle.write(line + "\n")
                handle.flush()
                os.fsync(handle.fileno())
        return True
    except OSError:
        _logger.error("Withdrawal log write failed; re-run account cleanup manually after any DB restore.",
                      extra={"user_id": str(user_id)})
        return False


def entries() -> list[tuple[UUID, datetime]]:
    path = log_path()
    if not path.exists():
        return []
    found: list[tuple[UUID, datetime]] = []
    with _file_lock(path, exclusive=False):
        with path.open(encoding="utf-8") as handle:
            for raw in handle:
                try:
                    row = json.loads(raw)
                    found.append((UUID(row["user_id"]), datetime.fromisoformat(row["deleted_at"])))
                except (ValueError, KeyError, TypeError):
                    _logger.warning("Skipped an unreadable withdrawal log line.")
    return found


def prune(now: datetime) -> int:
    """보관 기간이 지난 줄을 지운다. 지운 줄 수를 돌려준다."""
    path = log_path()
    if not path.exists():
        return 0
    cutoff = now - timedelta(days=keep_days())
    with _file_lock(path):
        with path.open("r+", encoding="utf-8") as handle:
            lines = handle.readlines()
            kept = []
            for raw in lines:
                try:
                    if datetime.fromisoformat(json.loads(raw)["deleted_at"]) >= cutoff:
                        kept.append(raw)
                except (ValueError, KeyError, TypeError):
                    kept.append(raw)  # 읽을 수 없는 줄은 사람이 확인하도록 남긴다
            handle.seek(0)
            handle.writelines(kept)
            handle.truncate()
            handle.flush()
            os.fsync(handle.fileno())
    return len(lines) - len(kept)
