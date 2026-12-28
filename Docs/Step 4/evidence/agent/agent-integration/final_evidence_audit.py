"""Offline document/link/provenance audit. No providers or databases are called."""

import argparse
import ast
from decimal import Decimal
import hashlib
import json
from pathlib import Path
import re
import statistics
import subprocess
from urllib.parse import unquote, urlsplit


ROOT = Path(__file__).resolve().parents[5]
REPORT = Path("Docs/Step 4/Auto-Healing_구현_결과서.md")
MAIN = "5df95bf0d413c9e1f6636a6f7189082fcd8c6f90"
QA = "7af30b08c27e75b69c3dc1864d39107fe08e4922"
BEFORE_CLEANUP = "a3b49ec4910f0ec4472787a06f6099a7d9ada5a2"
DOCS = [REPORT,
        Path("backend/agents/mcp_tools/README.md"),
        Path("Docs/Step 4/evidence/agent/agent-integration/Agent_제출전_통합점검_2026-12-23.md"),
        Path("Docs/Step 4/evidence/auto-healing/healing-history/Auto-Healing_구현_결과서_이력보존_2026-12-23.md")]


def git(*args):
    return subprocess.check_output(["git", *args], cwd=ROOT, stderr=subprocess.DEVNULL)


def exists_at(ref, path):
    return subprocess.run(["git", "cat-file", "-e", f"{ref}:{path}"], cwd=ROOT,
                          stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL).returncode == 0


def blob(ref, path):
    return git("rev-parse", f"{ref}:{path}").decode().strip()


def load(path):
    return json.loads((ROOT / path).read_text(encoding="utf-8"))


def prompt_hash(source):
    tree = ast.parse(source)
    value = next(ast.literal_eval(node.value) for node in tree.body if isinstance(node, ast.Assign)
                 and any(isinstance(t, ast.Name) and t.id == "SYSTEM_PROMPT" for t in node.targets))
    return {"sha256": hashlib.sha256(value.encode()).hexdigest(), "characters": len(value)}


def audit():
    links = []
    for doc in DOCS:
        text = (ROOT / doc).read_text(encoding="utf-8")
        for target in sorted(set(re.findall(r"\[[^\]\n]*\]\(([^)\n]+)\)", text))):
            url = urlsplit(target.strip("<>"))
            item = {"document": doc.as_posix(), "target": target}
            prefix = "/yubeenjjang/Final3team/blob/"
            if url.netloc == "github.com" and url.path.startswith(prefix):
                ref, _, path = unquote(url.path[len(prefix):]).partition("/")
                item.update(kind="fixed_git_object", ok=exists_at(ref, path))
            elif url.scheme or url.netloc:
                item.update(kind="external_not_requested", ok=None)
            elif not url.path:
                item.update(kind="anchor_not_checked", ok=None)
            else:
                path = (ROOT / doc.parent / unquote(url.path)).resolve()
                rel = path.relative_to(ROOT).as_posix()
                item.update(kind="relative_file", path=rel, ok=path.is_file(),
                            exists_on_main=exists_at(MAIN, rel),
                            included_in_document_packet=Path(rel) in DOCS)
            if url.fragment:
                item["fragment_check"] = "not_checked"
            links.append(item)

    components = ["backend/api/jobs/healing_worker.py", "backend/api/services/healing.py",
                  "backend/api/repositories/healing.py", "backend/api/healing/policy.py",
                  "backend/agents/healing_worker_adapter.py", "backend/agents/healing_model.py",
                  "backend/agents/mcp_tools/runner.py", "backend/agents/mcp_tools/client.py",
                  "backend/agents/mcp_tools/server.py", "backend/agents/festival_agent.py"]
    provenance = [{"path": p, "main_blob": blob(MAIN, p), "working_tree_sha256":
                   hashlib.sha256((ROOT / p).read_bytes()).hexdigest(),
                   "same_main_and_e4868333": blob(MAIN, p) == blob("e4868333", p),
                   "same_main_and_c80e4b06": blob(MAIN, p) == blob("c80e4b06", p),
                   "same_dayoung_and_main": (ROOT / p).read_text(encoding="utf-8") ==
                   git("show", f"{MAIN}:{p}").decode().replace("\r\n", "\n")}
                  for p in components]

    w51 = load("Docs/Step 4/evidence/auto-healing/w51/b1/runs/main_summary.json")
    groups = []
    for scenario in ("고유", "반복"):
        for arm in ("B0", "B1"):
            rows = [r for r in w51 if r["sc"] == scenario and r["arm"] == arm]
            groups.append({"scenario": scenario, "arm": arm, "valid_runs": len(rows),
                           "median_valid_rate": statistics.median(r["valid"] for r in rows),
                           "median_bad_windows": statistics.median(r["bad"] for r in rows)})

    qa_runs = []
    for filename in ("korean_3d65d5ee.json", "rag_ce963fb5.json", "rag_control_94aa2e25.json"):
        path = "Docs/Step 4/evidence/w72_model_regression/" + filename
        raw = git("show", f"{QA}:{path}")
        run = json.loads(raw)["run"]
        ledger = run.get("ledger_total", run)
        qa_runs.append({"file": path, "sha256": hashlib.sha256(raw).hexdigest(),
                        "code": run["repo_commit"], "done": run["done"],
                        "calls": ledger["calls"], "estimated_usd": str(ledger["usd"])})

    mcp_root = "Docs/Step 4/evidence/rag-mcp/mcp/"
    mcp = load(mcp_root + "MCP_HTTP_실제모델_날씨_비교_2026-12-21_대조.json")
    queue = load(mcp_root + "MCP_main_c80e4b06_A06큐_연속검증_2026-12-22.json")
    report = (ROOT / REPORT).read_text(encoding="utf-8")
    old_report = git("show", f"{BEFORE_CLEANUP}:{REPORT.as_posix()}").decode()
    old_section = old_report[old_report.index("## 2. 최신 main 통합과 교차 확인"):
                            old_report.index("### 12/22 최신 main e4868333: 실제 모델 실행 전 사전 검증")]
    old_appendix = old_report[old_report.index("### Auto-Healing 최종 통합 반영 및 회귀 검증 (12/21)"):]
    history = (ROOT / DOCS[-1]).read_text(encoding="utf-8")
    backend_changed = git("diff", "--name-only", BEFORE_CLEANUP, "--", "backend/").decode().splitlines()
    packages = []
    for package in ("jbb_package", "loghub_package"):
        base = ROOT / "Docs/Step 4/evidence/submission/data_submission" / package
        manifest = json.loads((base / "SOURCE-MANIFEST.json").read_text(encoding="utf-8"))
        files = []
        for row in manifest["files"]:
            path = base / row["name"]
            raw = path.read_bytes() if path.is_file() else b""
            files.append({"name": row["name"], "ok": path.is_file() and len(raw) == row["bytes"]
                          and hashlib.sha256(raw).hexdigest() == row["sha256"]})
        packages.append({"package": package, "file_count": len(files), "files": files})
    checks = {
        "no_missing_file_links": all(x["ok"] is not False for x in links),
        "relative_report_links_available_after_packet_merge": all(
            x.get("exists_on_main", True) or x.get("included_in_document_packet", False)
            for x in links if x["document"] == REPORT.as_posix()),
        "w51_ten_valid_rows": len(w51) == 10,
        "w51_summary_in_report": all(s in report for s in ("16.6% → 82.7%", "16.8%", "**10회**")),
        "w72_251_recorded_calls": sum(r["calls"] for r in qa_runs) == 251,
        "mcp_recorded_calls": mcp["actual_model_requests"] == 5 and mcp["actual_weather_provider_requests"] == 2,
        "mcp_queue_is_mock": queue["actual_model_calls"] == 0 and queue["external_provider_calls"] == 0,
        "historical_sections_preserved_verbatim": old_section in history and old_appendix in history,
        "original_submission_and_run_files_unchanged": not git("diff", "--name-only", BEFORE_CLEANUP, "--",
            "Docs/Step 4/evidence/submission/data_submission/", "Docs/Step 4/evidence/auto-healing/w51/",
            "Docs/Step 4/evidence/guardrails/w72_model_regression/").strip(),
        "backend_changes_are_documentation_only": all(p.endswith(".md") for p in backend_changed),
        "submission_package_manifests_match": all(f["ok"] for p in packages for f in p["files"]),
    }
    return {"date": "2026-12-23", "main": MAIN, "qa_source": QA,
            "dayoung_source_head": git("rev-parse", "HEAD").decode().strip(),
            "scope": "offline documents, Git objects and existing JSON only; no runtime re-execution",
            "content_comparison": "UTF-8 text with CRLF normalized to LF; working tree SHA-256 remains raw bytes",
            "documents": [{"path": p.as_posix(), "sha256_lf": hashlib.sha256(
                          (ROOT / p).read_text(encoding="utf-8").encode()).hexdigest()}
                          for p in DOCS],
            "live_calls_in_this_audit": 0, "checks": checks, "links": links,
            "component_provenance": provenance, "w51": groups,
            "submission_packages": packages,
            "w72_original_runs": qa_runs,
            "w72_total_estimated_usd": str(sum(Decimal(r["estimated_usd"]) for r in qa_runs)),
            "mcp": {"recorded_model_calls": mcp["actual_model_requests"],
                    "recorded_weather_calls": mcp["actual_weather_provider_requests"],
                    "recorded_estimated_usd": mcp["estimated_usd_without_cache_discount"],
                    "comparison_limit": mcp["comparison_limit"]},
            "prompts": {"main": prompt_hash(git("show", f"{MAIN}:backend/agents/festival_agent.py").decode()),
                        "dayoung": prompt_hash((ROOT / "backend/agents/festival_agent.py").read_text(encoding="utf-8"))},
            "limitations": ["No HTTP URL status check or fragment rendering", "No model, API, DB or browser trial",
                            "Git/source equality does not establish runtime equivalence or deployment completion"]}


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output", type=Path, required=True)
    args = parser.parse_args()
    result = audit()
    args.output.write_text(json.dumps(result, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"checks": result["checks"], "links": len(result["links"]),
                      "live_calls": 0}, ensure_ascii=False))
    raise SystemExit(0 if all(result["checks"].values()) else 1)
