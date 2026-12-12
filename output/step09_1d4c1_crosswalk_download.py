"""Fetch one public T-DATA subway ID crosswalk file; no service API or retry."""
import hashlib
import json
import re
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parent
TARGET = ROOT / "open_data" / "metro_official_id_crosswalk.csv"
RESULT = ROOT / "step09_1d4c1_crosswalk_download_result.json"
PAGE = "https://t-data.seoul.go.kr/dataprovide/trafficdataviewfile.do?data_id=10055"


def main():
    result = {"data_id": 10055, "public_page": PAGE, "service_api_calls": 0}
    if TARGET.exists():
        result.update(status="already_present", bytes=TARGET.stat().st_size,
                      sha256=hashlib.sha256(TARGET.read_bytes()).hexdigest())
    else:
        try:
            with httpx.Client(timeout=25, follow_redirects=False, trust_env=False) as client:
                page = client.get(PAGE)
                result["page_http"] = page.status_code
                if page.status_code == 200:
                    options = re.findall(r'<option value="(\d+)">([^<]+)</option>', page.text)
                    result["option_count"] = len(options)
                    if len(options) == 1:
                        file_id, _ = options[0]
                        response = client.get(f"https://t-data.seoul.go.kr/dataprovide/download.do?id={file_id}")
                        result["file_http"] = response.status_code
                        if response.status_code == 200 and len(response.content) < 10_000_000:
                            TARGET.write_bytes(response.content)
                            result.update(status="downloaded", bytes=len(response.content),
                                          sha256=hashlib.sha256(response.content).hexdigest())
            result.setdefault("status", "not_available")
        except (httpx.HTTPError, OSError, ValueError) as exc:
            result.update(status="failed", error_type=type(exc).__name__)
    RESULT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(result, ensure_ascii=False))


if __name__ == "__main__":
    main()
