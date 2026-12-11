"""Read each official public BIS/TOPIS CSV once and compare to local SHA-256.

Uses public download pages, no API key, no retry, no replacement of local CSVs.
"""

import hashlib
import json
import re
from datetime import datetime, timezone
from pathlib import Path

import httpx


ROOT = Path(__file__).resolve().parents[1]
SOURCE = ROOT / "output" / "road_source"
FILES = (
    (57, "bus_route_links.csv"),
    (58, "bus_route_nodes.csv"),
    (64, "bus_stops.csv"),
    (62, None),  # BIS section links, related source but not installed in runtime.
    (7, "standard_links.csv"),
    (1, "service_links.csv"),
    (2, "service_link_vertices.csv"),
)
report = {"checked_at_utc": datetime.now(timezone.utc).isoformat(),
          "public_file_downloads": 0, "service_api_calls": 0, "automatic_retries": 0,
          "files": []}
with httpx.Client(timeout=25, follow_redirects=False, trust_env=False) as client:
    for data_id, local_name in FILES:
        row = {"data_id": data_id, "local_file": local_name, "status": "attempted"}
        report["files"].append(row)
        try:
            page = client.get(
                f"https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id={data_id}")
            if page.status_code != 200:
                raise ValueError("official_page_http_error")
            text = page.content.decode("utf-8", "replace")
            options = re.findall(r'<option value="(\d+)">([^<]+)</option>', text)
            if len(options) != 1:
                row.update(status="ambiguous_file_options", option_count=len(options))
                continue
            file_id, file_name = options[0]
            row.update(official_file_name=file_name, official_file_id=file_id)
            report["public_file_downloads"] += 1
            response = client.get(f"https://t-data.seoul.go.kr/dataprovide/download.do?id={file_id}")
            if response.status_code != 200 or response.headers.get("content-type") != "application/octet-stream":
                raise ValueError("official_file_response_invalid")
            row["official_bytes"] = len(response.content)
            row["official_sha256"] = hashlib.sha256(response.content).hexdigest()
            if local_name:
                local = SOURCE / local_name
                row["local_bytes"] = local.stat().st_size
                row["local_sha256"] = hashlib.sha256(local.read_bytes()).hexdigest()
                row["byte_identical"] = row["local_sha256"] == row["official_sha256"]
            row["status"] = "compared"
        except (httpx.HTTPError, OSError, ValueError) as error:
            row["status"] = type(error).__name__
            # No retry: continue only to a different public file.

(ROOT / "output" / "step09_1c6_official_file_audit_result.json").write_text(
    json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
print(json.dumps(report, ensure_ascii=False))
