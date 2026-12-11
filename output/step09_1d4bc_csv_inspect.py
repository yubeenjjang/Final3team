"""Inspect downloaded public CSV schema and row counts without raw row output."""
import csv
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent / "open_data"
for name in ("metro_entrances_and_stops.csv", "metro_nearby_stop_exits.csv"):
    raw = (ROOT / name).read_bytes()
    for encoding in ("utf-8-sig", "cp949", "euc-kr"):
        try:
            text = raw.decode(encoding)
            rows = csv.reader(text.splitlines())
            fields = next(rows)
            first = next(rows)
            count = sum(1 for _ in rows) + 1
            print(json.dumps({"file": name, "encoding": encoding, "bytes": len(raw), "rows": count, "fields": fields, "first_public_row": first}, ensure_ascii=False))
            break
        except (UnicodeDecodeError, StopIteration):
            continue
