"""Build/reuse local graph and aggregate fixed public-point reference routes."""
import csv
import ctypes
import json
import os
import sys
from collections import Counter
from pathlib import Path
from time import perf_counter

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT / "open_data" / "python_deps"))
sys.path.insert(0, str(ROOT.parent / "backend"))

from api.services.osm_walk_graph import WalkGraph, build_cache, citydata_geometry, distance_m  # noqa: E402

PBF = ROOT / "open_data" / "seoul-non-military.osm.pbf"
MEASURE = os.environ.get("C2_MEASURE_REBUILD") == "1"
CACHE = ROOT / "open_data" / ("osm_walk_seoul_v1_measure.sqlite" if MEASURE else "osm_walk_seoul_v1.sqlite")
RESULT = ROOT / ("step09_1d4c2_osm_measure_result.json" if MEASURE else "step09_1d4c2_osm_probe_result.json")
BBOX = (37.4, 37.75, 126.75, 127.25)
ORIGIN = (37.5734095, 126.9769211)  # public Gwanghwamun fixed point, not a private origin


def rss_mb():
    if sys.platform != "win32":
        return None
    class Memory(ctypes.Structure):
        _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong)] + [
            (field, ctypes.c_size_t) for field in (
                "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
                "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
    memory = Memory()
    memory.cb = ctypes.sizeof(memory)
    kernel = ctypes.windll.kernel32
    psapi = ctypes.windll.psapi
    from ctypes import wintypes
    kernel.GetCurrentProcess.restype = wintypes.HANDLE
    psapi.GetProcessMemoryInfo.argtypes = [wintypes.HANDLE, ctypes.c_void_p, wintypes.DWORD]
    ok = psapi.GetProcessMemoryInfo(kernel.GetCurrentProcess(), ctypes.byref(memory), ctypes.sizeof(memory))
    return {"current_mb": round(memory.WorkingSetSize / 1_048_576, 1),
            "process_peak_mb": round(memory.PeakWorkingSetSize / 1_048_576, 1)} if ok else None


def public_bus_stops():
    stops = {}
    with (ROOT / "road_source" / "bus_stops.csv").open(encoding="utf-8-sig", newline="") as source:
        reader = csv.reader(source)
        next(reader, None)
        for raw in reader:
            row = [value.lstrip("\ufeff").strip() for value in raw]
            try:
                point = (float(row[11]), float(row[10]))
                code = row[0]
            except (ValueError, IndexError):
                continue
            if code.isdecimal() and len(code) == 9 and BBOX[0] <= point[0] <= BBOX[1] and BBOX[2] <= point[1] <= BBOX[3]:
                stops.setdefault(code, []).append(point)
    return [values[0] for values in stops.values() if len(values) == 1]


def compact(result):
    output = {key: value for key, value in result.items() if key != "path"}
    if result.get("path"):
        output["citydata"] = citydata_geometry(result["path"])
        output["path_node_count"] = len(result["path"])
    return output


def main():
    started = perf_counter()
    before = rss_mb()
    built = build_cache(PBF, CACHE, BBOX)
    after_build = rss_mb()
    graph = WalkGraph(CACHE)
    all_stops = public_bus_stops()
    first20 = sorted(all_stops, key=lambda point: distance_m(ORIGIN, point))[:20]
    # Same deterministic public BIS pair used in B/C, selected without crowd values.
    pairs = {
        "public_place_to_bis_stop": (ORIGIN, first20[0]),
        "bis_stop_pair": (first20[0], first20[6]),
    }
    # Graph nodes themselves provide an exact-endpoint sanity check, not a real transit leg.
    exact = graph.nearest(ORIGIN)
    if len(exact) >= 2:
        pairs["osm_node_sanity"] = (exact[0].point, exact[1].point)
    results = {}
    for name, (start, end) in pairs.items():
        results[name] = {"direct_distance_m": round(distance_m(start, end), 2)}
        for profile in ("strict", "extended"):
            cold = graph.find(start, end, profile=profile)
            warm = graph.find(start, end, profile=profile)
            results[name][profile] = {"first": compact(cold), "repeat_search_ms": warm.get("search_ms"),
                                      "repeat_same_status": warm["status"] == cold["status"]}
    counts = Counter()
    # Small fixed, crowd-blind sample from public BIS points within 500m of the fixed origin.
    for i in range(min(10, len(first20)-1)):
        a, b = first20[i], first20[i+1]
        if not 50 <= distance_m(a, b) <= 500:
            continue
        for profile in ("strict", "extended"):
            counts[f"{profile}:{graph.find(a, b, profile=profile)['status']}"] += 1
    report = {"source": "previously downloaded public Seoul OSM PBF and BIS stops",
              "service_api_calls": 0, "pbf_bytes": PBF.stat().st_size,
              "bbox_wgs84": BBOX, "cache_build": built, "cache_bytes": CACHE.stat().st_size,
              "rss_mb_before": before, "rss_mb_after_build": after_build,
              "rss_mb_after_queries": rss_mb(), "elapsed_s": round(perf_counter()-started, 2),
              "public_bis_unique_stops_in_bbox": len(all_stops), "fixed_samples": results,
              "consecutive_public_bis_pair_status": dict(counts),
              "actual_kakao_walk_restored": 0,
              "citydata_fresh_observation_rate": None}
    RESULT.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps({key: value for key, value in report.items() if key != "fixed_samples"}, ensure_ascii=False))


if __name__ == "__main__":
    main()
