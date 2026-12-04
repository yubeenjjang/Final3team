"""One-off local 8001 A06 verification. Restores the previous 8001 server."""

import json
import os
import signal
import subprocess
import sys
import time
from pathlib import Path

import httpx2
from dotenv import dotenv_values

ROOT = Path(__file__).resolve().parents[2]
BACKEND = ROOT / "backend"
BASE = "http://127.0.0.1:8001"
FESTIVAL = "fst_01M835B57450M888RBNEFVRWWA"
EXPECTED_COMMAND = ["python", "-m", "uvicorn", "api.main:app", "--host", "127.0.0.1", "--port", "8001"]


def listener_pid():
    for process in Path("/proc").iterdir():
        if not process.name.isdigit():
            continue
        try:
            command = (process / "cmdline").read_bytes().split(b"\0")
            decoded = [part.decode() for part in command if part]
            if decoded == EXPECTED_COMMAND:
                return int(process.name)
        except (OSError, UnicodeDecodeError):
            pass
    raise RuntimeError("expected 8001 validation process not found; no process was stopped")


def wait_port(up):
    for _ in range(300):
        try:
            with httpx2.Client(timeout=1) as client:
                client.get(BASE + "/api/v1/health")
            if up:
                return
        except Exception:
            if not up:
                return
        time.sleep(0.1)
    raise RuntimeError("8001 port did not reach expected state")


def run_case(scenario, env):
    request_id = f"crowd-demo-network-{scenario}-{int(time.time())}"
    case_env = dict(env, ASSISTANT_CROWD_DEMO_SCENARIO=scenario,
                    ASSISTANT_CROWD_DEMO_REQUEST_ID=request_id)
    process = subprocess.Popen([sys.executable, "-m", "uvicorn", "api.main:app",
        "--host", "127.0.0.1", "--port", "8001"], cwd=BACKEND,
        env=case_env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        try:
            wait_port(True)
        except RuntimeError:
            print("SERVER_START_EXIT " + str(process.poll()), flush=True)
            raise
        start = time.monotonic()
        with httpx2.Client(base_url=BASE, timeout=80) as client:
            submitted = client.post("/api/v1/assistant/query", json={"request_id": request_id,
                "message": "서울빛초롱축제 주변 혼잡도를 알려줘",
                "context": {"festival_id": FESTIVAL}})
            submitted.raise_for_status()
            run = submitted.json()
            headers = {"X-Run-Access-Token": run["run_access_token"]}
            first = client.get(run["status_url"], headers=headers)
            second = client.get(run["status_url"], headers=headers)
            first.raise_for_status()
            second.raise_for_status()
            result = second.json()
        evidence = {"scenario": scenario, "first_status": first.json()["run_status"],
                    "final_status": result["run_status"], "answer": result.get("answer"),
                    "is_mock": result.get("is_mock"), "used_tools": result.get("used_tools"),
                    "elapsed_seconds": round(time.monotonic() - start, 2)}
        print("NETWORK_EVIDENCE " + json.dumps(evidence, ensure_ascii=False), flush=True)
        assert evidence["first_status"] == "running"
        assert evidence["final_status"] == "succeeded"
        assert evidence["is_mock"] is True
        assert len(evidence["used_tools"]) == 2
        assert "시연용 모의 데이터" in evidence["answer"]
        assert ("확인할 수 없습니다" not in evidence["answer"]) == (scenario == "recovered")
    finally:
        process.terminate()
        try:
            process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()
        wait_port(False)


def main():
    original_pid = listener_pid()
    process_dir = Path("/proc") / str(original_pid)
    original_cwd = (process_dir / "cwd").resolve()
    original_env = dict(entry.decode().split("=", 1) for entry in
                        (process_dir / "environ").read_bytes().split(b"\0") if b"=" in entry)
    secrets = dotenv_values(ROOT / ".env")
    assert secrets.get("OPENAI_API_KEY") and secrets.get("CROWD_RECHECK_TOKEN")
    env = dict(os.environ, **{key: value for key, value in secrets.items() if value is not None})
    env.update({"APP_ENV": "local", "FESTIVAL_DATA": "db", "CROWD_PROVIDER": "mock",
        "CROWD_SEOUL_DAILY_LIMIT": "0", "ROUTE_PROVIDER": "mock", "ASSISTANT_PROVIDER": "openai",
        "ASSISTANT_FESTIVAL_RUNNER": "agents.festival_agent:run",
        "ASSISTANT_INTERNAL_API_BASE": BASE + "/api/v1", "UTIC_ENABLED": "false",
        "ASSISTANT_ALLOW_MOCK_DATA": "0", "ASSISTANT_CROWD_DEMO_ENABLED": "true",
        "ASSISTANT_CROWD_DEMO_FESTIVAL_ID": FESTIVAL})
    os.kill(original_pid, signal.SIGTERM)
    wait_port(False)
    time.sleep(2)
    try:
        for scenario in ("recovered", "failed", "repeated"):
            run_case(scenario, env)
    finally:
        restored = subprocess.Popen(EXPECTED_COMMAND, cwd=original_cwd,
                                    env=original_env, stdout=subprocess.DEVNULL,
                                    stderr=subprocess.DEVNULL, start_new_session=True)
        wait_port(True)
        print("RESTORED_8001 " + str(restored.pid), flush=True)


if __name__ == "__main__":
    main()
