"""Download only selected anonymous T-DATA public files, no service API or retry."""
import hashlib
import json
import re
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
DEST = ROOT / "open_data"
DATASETS = {10045: "metro_entrances_and_stops", 10046: "metro_nearby_stop_exits"}


def main():
    DEST.mkdir(exist_ok=True)
    result = []
    with httpx.Client(timeout=25, follow_redirects=False, trust_env=False) as client:
        for data_id, name in DATASETS.items():
            row = {"data_id": data_id, "public_page": f"https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id={data_id}", "service_api_calls": 0}
            result.append(row)
            target = DEST / f"{name}.csv"
            if target.exists():
                row.update(status="already_present", bytes=target.stat().st_size, sha256=hashlib.sha256(target.read_bytes()).hexdigest())
                continue
            try:
                page = client.get(row["public_page"])
                row["page_http"] = page.status_code
                if page.status_code != 200:
                    row["status"] = "page_unavailable"
                    continue
                options = re.findall(r'<option value="(\d+)">([^<]+)</option>', page.text)
                row["option_count"] = len(options)
                if len(options) != 1:
                    row["status"] = "no_unique_public_file"
                    continue
                file_id, file_name = options[0]
                row["official_file_name"] = file_name
                response = client.get(f"https://t-data.seoul.go.kr/dataprovide/download.do?id={file_id}")
                row["file_http"] = response.status_code
                if response.status_code != 200 or response.headers.get("content-type") != "application/octet-stream":
                    row["status"] = "file_unavailable"
                    continue
                target.write_bytes(response.content)
                row.update(status="downloaded", local_file=str(target.relative_to(ROOT)), bytes=len(response.content), sha256=hashlib.sha256(response.content).hexdigest())
            except (httpx.HTTPError, OSError, ValueError) as error:
                row.update(status="download_failed", error_type=type(error).__name__)
    (ROOT / "step09_1d4bc_public_download_result.json").write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
