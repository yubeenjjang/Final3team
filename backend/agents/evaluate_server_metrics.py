"""Reproduce server telemetry -> incident -> fixed Diagnosis in disposable Docker.

Default mode is preflight only. --execute creates its own containers, never
uses configured DB/Redis URLs, never calls a real route provider or model,
and does not submit A19. Run on Linux/WSL with Docker and development deps.
"""

import argparse
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import secrets
import socket
import subprocess
import sys
import time
from uuid import uuid4


def manifest():
    root = Path(__file__).resolve().parents[2]
    files = [Path(__file__), root / "backend/api/healing/metrics.py",
             root / "backend/agents/healing_input.py",
             root / "backend/agents/healing_service_adapter.py"]
    files += sorted((root / "Docs/Step 2/db").glob("[0-9][0-9][0-9]_*.sql"))
    revision = subprocess.run(["git", "rev-parse", "HEAD"], cwd=root,
                              capture_output=True, text=True)
    return {"code_commit": revision.stdout.strip() if revision.returncode == 0 else None,
            "source_sha256": {p.relative_to(root).as_posix(): hashlib.sha256(p.read_bytes()).hexdigest()
                              for p in files},
            "settings": {"baseline_s": 40, "fault_s": 70, "collection_wait_s": 35,
                         "offered_rps": 2, "provider_delay_s": 3.5, "threshold_ms": 3000,
                         "route_rate_limit_per_min": 1000, "destination_step_degrees": .001},
            "scope": "server telemetry and fixed uncertain diagnosis; no automatic worker or recovery"}


def create_app():
    """Uvicorn factory used only by this executable's private child process."""
    if os.getenv("NOL_SERVER_METRICS_EVAL") != "disposable_fixture_only":
        raise RuntimeError("evaluation-only application")
    from api.main import app
    from api.services import real_routes
    from api.repositories.route_store import RouteStore
    from tests.routes.test_p9_real_routes import Clock, FakeProvider, FakeQuota

    clock = Clock(datetime.now(timezone.utc))

    class DelayedProvider(FakeProvider):
        def query(self, query):
            if Path(os.environ["NOL_SERVER_METRICS_FAULT_FILE"]).exists():
                time.sleep(3.5)
            return super().query(query)

    service = real_routes.RealRouteService(
        tmap=lambda: DelayedProvider("tmap", clock), kakao=lambda: DelayedProvider("kakao", clock),
        quota=FakeQuota(), now=lambda: clock.now, store=RouteStore())
    real_routes.get_service = lambda: service
    return app


def _docker(*args):
    result = subprocess.run(["docker", *args], capture_output=True, text=True)
    if result.returncode:
        raise RuntimeError("disposable Docker operation failed")
    return result.stdout.strip()


def execute(report):
    import tempfile
    import httpx2
    import psycopg
    from psycopg import sql

    names = ["nol-agent-metrics-" + uuid4().hex[:12] + suffix for suffix in ("-db", "-redis")]
    created, processes = [], []
    password = secrets.token_hex(24)
    old_env = os.environ.copy()
    try:
        _docker("run", "-d", "--name", names[0], "-e", "POSTGRES_PASSWORD=" + password,
                "pgvector/pgvector:pg17")
        created.append(names[0])
        _docker("run", "-d", "--name", names[1], "redis:7-alpine")
        created.append(names[1])
        hosts = [json.loads(_docker("inspect", name))[0]["NetworkSettings"]["Networks"]["bridge"]["IPAddress"]
                 for name in names]
        dsn = f"postgresql://postgres:{password}@{hosts[0]}/postgres"
        for _ in range(100):
            try:
                with psycopg.connect(dsn):
                    break
            except psycopg.OperationalError:
                time.sleep(.2)
        else:
            raise RuntimeError("disposable database not ready")
        from shared.db.migrate import apply_migrations
        report["migration_count"] = len(apply_migrations(dsn))
        with psycopg.connect(dsn) as db:
            db.execute(sql.SQL("ALTER ROLE noldaga_app PASSWORD {}").format(sql.Literal(password)))

        env = old_env.copy()
        for key in list(env):
            if (key.startswith(("DB_", "TEST_DB_", "ASSISTANT_", "ROUTE_"))
                    or key in {"OPENAI_API_KEY", "TMAP_APP_KEY", "KAKAO_REST_API_KEY", "REDIS_URL"}):
                env.pop(key)
        env.update(PYTHON_DOTENV_DISABLED="1", APP_ENV="dev", NO_PROXY="*", no_proxy="*",
                   DB_HOST=hosts[0], DB_PORT="5432", DB_NAME="postgres",
                   DB_USER_USERNAME="noldaga_app", DB_USER_PASSWORD=password,
                   DB_SERVICE_USERNAME="postgres", DB_SERVICE_PASSWORD=password,
                   AUTH_PROVIDER="db", ASSISTANT_PROVIDER="mock", ROUTE_PROVIDER="real", ROUTE_STORE="db",
                   FESTIVAL_DATA="db", REDIS_URL="redis://" + hosts[1] + ":6379/0",
                   ROUTE_METRICS_ENABLED="true", ROUTE_DETECTION_P95_MS="3000",
                   ROUTE_RATE_LIMIT_PER_MIN="1000", ROUTE_DEMO_SCENARIOS="false",
                   NOL_SERVER_METRICS_EVAL="disposable_fixture_only")
        for key in ("WEATHER_PROVIDER", "CROWD_PROVIDER", "BUS_CROWD_PROVIDER", "NOTICES_PROVIDER",
                    "FACILITIES_PROVIDER", "ROAD_TRAFFIC_PROVIDER", "TRANSIT_PROVIDER",
                    "TRAFFIC_INCIDENT_PROVIDER", "VISIT_FORECAST_PROVIDER"):
            env[key] = "mock"
        for key in ("JWT_SECRET", "ROUTE_KEY_SECRET", "ASSISTANT_TOKEN_SECRET"):
            env[key] = secrets.token_hex(32)
        root = Path(__file__).resolve().parents[2]
        env["PYTHONPATH"] = str(root / "backend") + os.pathsep + str(root)
        os.environ.clear()
        os.environ.update(env)
        uid, fid = uuid4(), "fst_" + uuid4().hex[:20]
        with psycopg.connect(dsn) as db:
            db.execute("INSERT INTO users(user_id,email,password_hash) VALUES (%s,%s,'!')",
                       (uid, str(uid) + "@example.test"))
            db.execute("INSERT INTO profiles(user_id,display_name) VALUES (%s,%s)", (uid, uid.hex[:12]))
            db.execute("""INSERT INTO festivals(festival_id,title,venue_name,region_code,category,
                source_class_level2,latitude,longitude,published_at,review_status,start_date,end_date)
                VALUES (%s,'fixture','fixture','SEOUL','festival','EV01',37.5,127.0,now(),
                        'approved',CURRENT_DATE,CURRENT_DATE)""", (fid,))
        from api.auth.tokens import issue_access_token
        headers = {"Authorization": "Bearer " + issue_access_token(uid, "user", datetime.now(timezone.utc), 600)}
        with tempfile.TemporaryDirectory(prefix="nol-agent-metrics-") as temporary:
            fault = Path(temporary) / "fault.enabled"
            env["NOL_SERVER_METRICS_FAULT_FILE"] = str(fault)
            with socket.socket() as sock:
                sock.bind(("127.0.0.1", 0))
                port = sock.getsockname()[1]
            process = subprocess.Popen([sys.executable, "-m", "uvicorn",
                "agents.evaluate_server_metrics:create_app", "--factory", "--host", "127.0.0.1",
                "--port", str(port), "--no-access-log"], cwd=root, env=env,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            processes.append(process)
            with httpx2.Client(base_url=f"http://127.0.0.1:{port}", timeout=15) as client:
                for _ in range(100):
                    if process.poll() is not None:
                        raise RuntimeError("evaluation API startup failed")
                    try:
                        if client.get("/api/v1/health").status_code == 200:
                            break
                    except httpx2.HTTPError:
                        pass
                    time.sleep(.2)
                else:
                    raise RuntimeError("evaluation API not ready")
                time.sleep(10 - time.time() % 10 + .2)
                started = datetime.now(timezone.utc)
                def offer(index):
                    before = time.monotonic()
                    try:
                        response = client.post("/api/v1/routes/return", headers=headers, json={
                            "request_id": "metric-" + uuid4().hex, "festival_id": fid,
                            "destination": {"lat": 37.51 + index * .001, "lng": 127.01},
                            "travel_mode": "transit"})
                        status = response.status_code
                    except httpx2.HTTPError:
                        status = "transport_error"
                    return {"index": index, "http_status": status,
                            "response_ms": round((time.monotonic() - before) * 1000, 3)}
                futures = []
                with ThreadPoolExecutor(max_workers=16) as pool:
                    for stage, duration in (("baseline", 40), ("fault", 70)):
                        if stage == "fault":
                            fault.touch()
                        print("stage=" + stage, flush=True)
                        until = time.monotonic() + duration
                        while time.monotonic() < until:
                            futures.append(pool.submit(offer, len(futures)))
                            time.sleep(.5)
                    fault.unlink(missing_ok=True)
                    report["requests"] = [f.result() for f in futures]
                print("stage=collecting", flush=True)
                time.sleep(35)

            from psycopg.rows import dict_row
            with psycopg.connect(dsn, row_factory=dict_row) as db:
                # Decimal metrics are serialized by main without including route bodies.
                report["windows"] = db.execute("""SELECT metric_id,window_at,offered_requests,
                    valid_completed_count,rejections,timeouts,errors,p95_ms,internal_p95_ms,
                    upstream_p95_ms,cache_hits,backend_execution_count FROM route_query_metrics
                    WHERE phase='live' AND window_at >= %s ORDER BY window_at""", (started,)).fetchall()
                incidents = db.execute("SELECT incident_id FROM incident_logs WHERE detected_at >= %s",
                                       (started,)).fetchall()
            report["responses"] = dict(Counter(str(r["http_status"]) for r in report["requests"]))
            report["incident_count"] = len(incidents)
            if len(incidents) != 1:
                report.update(passed=False, reason="expected_one_incident")
                return
            from api.services import healing
            from agents.healing_input import normalize_diagnosis_snapshot
            from agents.healing_service_adapter import prepare_a2_with_internal_service
            iid = incidents[0]["incident_id"]
            snapshot = healing.build_diagnosis_input(iid)
            normalized = normalize_diagnosis_snapshot(snapshot)
            called = []
            def judge(context):
                called.append(True)
                return {"cause": "uncertain", "evidence_refs": [context["metric_id"]]}
            result = prepare_a2_with_internal_service(iid, service=healing,
                diagnosis_judge=judge, recovery_judge=lambda _: None)
            with psycopg.connect(dsn) as db:
                counts = {table: db.execute("SELECT count(*) FROM " + table + " WHERE incident_id=%s",
                          (iid,)).fetchone()[0] for table in
                          ("recovery_plans", "recovery_reservations", "recovery_attempts")}
            report.update(incident_id=iid, detection=snapshot["detection"],
                impact_30s=snapshot["impact_30s"], baseline_30s=normalized["baseline_30s"],
                agent_called=bool(called), agent_decision=result["decision"], agent_reason=result["reason"],
                recovery_record_counts=counts,
                passed=bool(called) and result["reason"] == "cause_uncertain"
                    and result["a19_body"] is None and not any(counts.values())
                    and snapshot["impact_30s"]["complete"]
                    and snapshot["metric_id"] == snapshot["detection"]["evidence_refs"][-1]
                    and snapshot["impact_30s"]["metric_ids"] == snapshot["detection"]["evidence_refs"])
    finally:
        for process in processes:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
        # Only containers created by this invocation are ever removed.
        for name in reversed(created):
            subprocess.run(["docker", "rm", "-f", "-v", name], stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        os.environ.clear()
        os.environ.update(old_env)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--execute", action="store_true")
    args = parser.parse_args()
    report = {"mode": "execute" if args.execute else "preflight", **manifest()}
    if args.execute:
        try:
            execute(report)
        except Exception as error:
            report.update(passed=False, error_type=type(error).__name__)
    args.output.write_text(json.dumps(report, ensure_ascii=False, indent=2, default=str) + "\n", encoding="utf-8")
    print("evaluation report saved; mode=" + report["mode"])
    if args.execute and not report.get("passed"):
        raise SystemExit(1)


if __name__ == "__main__":
    main()
