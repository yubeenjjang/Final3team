"""DB 시험(TEST_DB_URL / TEST_DB_APP_URL) 수집 가드 검증."""

from __future__ import annotations

import os
import secrets
import subprocess
import sys
from pathlib import Path

import pytest

_CONFTEST_PATH = Path(__file__).resolve().parent / "conftest.py"


def _fake_url(role: str, token: str = "test") -> str:
    return f"postgresql+psycopg://{role}:{token}@127.0.0.1:55470/noldaga"


def _setup_fake_suite(tmp_path: Path) -> Path:
    """실제 backend/tests/conftest.py의 수집 훅만 불러오는 작은 가짜 시험 폴더를 만든다."""
    conftest_code = (
        "import importlib.util\n"
        f"_spec = importlib.util.spec_from_file_location('_real_backend_conftest', {_CONFTEST_PATH.as_posix()!r})\n"
        "assert _spec is not None and _spec.loader is not None\n"
        "_mod = importlib.util.module_from_spec(_spec)\n"
        "_spec.loader.exec_module(_mod)\n"
        "pytest_configure = _mod.pytest_configure\n"
        "pytest_collection_modifyitems = _mod.pytest_collection_modifyitems\n"
    )
    (tmp_path / "conftest.py").write_text(conftest_code, encoding="utf-8")
    (tmp_path / "test_plain.py").write_text(
        "def test_non_db():\n"
        "    assert True\n",
        encoding="utf-8",
    )
    (tmp_path / "test_with_db.py").write_text(
        "import pytest\n\n"
        "@pytest.mark.db\n"
        "def test_needs_db():\n"
        "    assert True\n",
        encoding="utf-8",
    )
    return tmp_path


def _run_fake_pytest(
    suite_dir: Path,
    *extra_args: str,
    env_overrides: dict[str, str | None] | None = None,
) -> subprocess.CompletedProcess[str]:
    env = os.environ.copy()
    for key in ("TEST_DB_URL", "TEST_DB_APP_URL", "TEST_DB_MIGRATION_URL"):
        env.pop(key, None)
    if env_overrides:
        for key, value in env_overrides.items():
            if value is None:
                env.pop(key, None)
            else:
                env[key] = value
    return subprocess.run(
        [sys.executable, "-m", "pytest", "-q", *extra_args],
        cwd=str(suite_dir),
        env=env,
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )


def test_without_db_url_skips_db_tests_and_exits_zero(tmp_path: Path) -> None:
    """① TEST_DB_URL이 없으면 db 시험은 skip되고 정상 종료(0)한다."""
    suite = _setup_fake_suite(tmp_path)
    result = _run_fake_pytest(suite)
    output = result.stdout + result.stderr

    assert result.returncode == int(pytest.ExitCode.OK), output
    assert "1 passed" in output
    assert "1 skipped" in output


def test_blank_db_url_is_treated_as_unset(tmp_path: Path) -> None:
    """TEST_DB_URL이 공백뿐이면 없는 것으로 보고 db 시험을 skip한다."""
    suite = _setup_fake_suite(tmp_path)
    result = _run_fake_pytest(suite, env_overrides={"TEST_DB_URL": "   "})
    output = result.stdout + result.stderr

    assert result.returncode == int(pytest.ExitCode.OK), output
    assert "1 passed" in output
    assert "1 skipped" in output


def test_with_db_url_and_missing_app_url_exits_with_guidance(tmp_path: Path) -> None:
    """② TEST_DB_URL이 있고 TEST_DB_APP_URL이 없으면 안내와 함께 종료 코드 4로 멈춘다."""
    suite = _setup_fake_suite(tmp_path)
    probe = f"probe{secrets.token_hex(4)}"
    result = _run_fake_pytest(suite, env_overrides={"TEST_DB_URL": _fake_url("noldaga_service", probe)})
    output = result.stdout + result.stderr

    assert result.returncode == int(pytest.ExitCode.USAGE_ERROR), output
    assert "TEST_DB_APP_URL" in output
    assert "noldaga_service" in output
    assert "noldaga_app" in output
    assert "SET LOCAL ROLE noldaga_app" in output
    assert "TEST_DB_APP_URL=postgresql+psycopg://noldaga_app:<비밀번호>@127.0.0.1:<포트>/noldaga" in output
    assert "backend/Doc/auth/IMP-PLAN.md" in output
    assert probe not in output


def test_with_both_db_urls_does_not_stop(tmp_path: Path) -> None:
    """③ TEST_DB_URL과 TEST_DB_APP_URL이 모두 있으면 멈추지 않고 시험을 실행한다."""
    suite = _setup_fake_suite(tmp_path)
    result = _run_fake_pytest(
        suite,
        env_overrides={
            "TEST_DB_URL": _fake_url("noldaga_service"),
            "TEST_DB_APP_URL": _fake_url("noldaga_app"),
        },
    )
    output = result.stdout + result.stderr

    assert result.returncode == int(pytest.ExitCode.OK), output
    assert "2 passed" in output


def test_without_collected_db_tests_does_not_stop(tmp_path: Path) -> None:
    """④ db 표시 시험이 수집되지 않으면 TEST_DB_URL만 있어도 멈추지 않는다."""
    suite = _setup_fake_suite(tmp_path)
    env = {"TEST_DB_URL": _fake_url("noldaga_service")}

    by_file = _run_fake_pytest(suite, "test_plain.py", env_overrides=env)
    assert by_file.returncode == int(pytest.ExitCode.OK), by_file.stdout + by_file.stderr
    assert "1 passed" in by_file.stdout

    by_mark = _run_fake_pytest(suite, "-m", "not db", env_overrides=env)
    assert by_mark.returncode == int(pytest.ExitCode.OK), by_mark.stdout + by_mark.stderr
    assert "1 passed" in by_mark.stdout


@pytest.mark.parametrize("blank_value", ["", "   ", "\t\n "])
def test_with_blank_app_url_exits_with_guidance(tmp_path: Path, blank_value: str) -> None:
    """⑤ TEST_DB_APP_URL이 빈 문자열이거나 공백뿐이면 없는 것으로 보고 멈춘다."""
    suite = _setup_fake_suite(tmp_path)
    result = _run_fake_pytest(
        suite,
        env_overrides={
            "TEST_DB_URL": _fake_url("noldaga_service"),
            "TEST_DB_APP_URL": blank_value,
        },
    )
    output = result.stdout + result.stderr

    assert result.returncode == int(pytest.ExitCode.USAGE_ERROR), output
    assert "TEST_DB_APP_URL" in output
    assert "backend/Doc/auth/IMP-PLAN.md" in output
