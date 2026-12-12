"""Offline OSM walking graph and conservative point-to-point route references.

Build requires pyosmium; read/query uses Python stdlib only. Graph routes are
independent OSM references, never Kakao walking legs or observed travel time.
"""

import hashlib
import heapq
import json
import math
import os
import sqlite3
import tempfile
from collections import Counter, OrderedDict, defaultdict
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path
from time import perf_counter
from typing import Any

STRICT = frozenset({"footway", "pedestrian", "path", "steps", "corridor"})
EXTENDED = frozenset({"living_street", "residential", "service"})
BLOCKED = frozenset({"no", "private"})
MAX_ANCHOR_OFFSET_M = 40.0
# A point near an OSM node has no verified connector. This tolerance only
# accommodates coordinate serialization, not an inferred walking segment.
CONTINUITY_TOLERANCE_M = 0.05
SCHEMA = 1


def distance_m(a: tuple[float, float], b: tuple[float, float]) -> float:
    lat1, lon1, lat2, lon2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    value = math.sin((lat2 - lat1) / 2) ** 2 + math.cos(lat1) * math.cos(lat2) * math.sin((lon2 - lon1) / 2) ** 2
    return 6_371_000 * 2 * math.asin(min(1.0, math.sqrt(value)))


def _layer(tags: Any) -> int | None:
    raw = tags.get("layer")
    if raw is not None:
        try:
            number = int(raw)
        except (ValueError, TypeError):
            return None
        return number if -5 <= number <= 5 else None
    if tags.get("bridge") in ("yes", "true", "1"):
        return 1
    if tags.get("tunnel") in ("yes", "true", "1") or tags.get("location") == "underground":
        return -1
    return 0


def _way_class(tags: Any) -> tuple[int, int] | None:
    highway = tags.get("highway")
    if tags.get("foot") in BLOCKED or tags.get("access") in BLOCKED:
        return None
    if tags.get("footway") == "no" or tags.get("crossing") == "no":
        return None
    layer = _layer(tags)
    if layer is None:
        return None
    if highway in STRICT:
        return 1, layer
    if highway in EXTENDED and tags.get("motorroad") != "yes":
        return 2, layer
    return None


def _in_bbox(point: tuple[float, float], bbox: tuple[float, float, float, float]) -> bool:
    return bbox[0] <= point[0] <= bbox[1] and bbox[2] <= point[1] <= bbox[3]


def build_cache(
    pbf: Path, target: Path, bbox: tuple[float, float, float, float],
) -> dict[str, Any]:
    """Build one immutable SQLite cache. Existing caches are never overwritten."""
    if len(bbox) != 4 or not (33 <= bbox[0] < bbox[1] <= 39 and 124 <= bbox[2] < bbox[3] <= 132):
        raise ValueError("invalid WGS84 bbox")
    if target.exists():
        with pbf.open("rb") as source:
            digest = hashlib.file_digest(source, "sha256").hexdigest()
        with closing(sqlite3.connect(f"file:{target.as_posix()}?mode=ro", uri=True)) as db:
            existing = {name: json.loads(value) for name, value in db.execute("SELECT name,value FROM meta")}
        if (existing.get("schema") != SCHEMA or existing.get("pbf_sha256") != digest
                or existing.get("bbox") != list(bbox)
                or existing.get("filters") != {"strict": sorted(STRICT), "extended": sorted(EXTENDED)}):
            raise ValueError("cache_source_or_filter_mismatch")
        return {"status": "already_present", "bytes": target.stat().st_size}
    try:
        import osmium
    except ImportError as exc:
        raise RuntimeError("offline build requires pyosmium") from exc

    class Handler(osmium.SimpleHandler):
        def __init__(self):
            super().__init__()
            self.nodes: dict[tuple[int, int], tuple[float, float]] = {}
            self.edges: list[tuple[tuple[int, int], tuple[int, int], float, int, int, str, int, int]] = []
            self.counts: Counter[str] = Counter()

        def way(self, way):
            selected = _way_class(way.tags)
            if selected is None:
                self.counts["excluded_way"] += 1
                return
            profile, level = selected
            kind = str(way.tags.get("highway"))
            crossing = int(way.tags.get("footway") == "crossing" or way.tags.get("crossing") is not None)
            if crossing:
                self.counts["tagged_crossing_way"] += 1
            if level > 0:
                self.counts["elevated_way"] += 1
            if level < 0:
                self.counts["underground_way"] += 1
            one_way = way.tags.get("oneway:foot") == "yes" or way.tags.get("conveying") == "forward"
            reverse = way.tags.get("conveying") == "backward"
            positions = []
            for item in way.nodes:
                if item.location.valid():
                    point = (item.location.lat, item.location.lon)
                    positions.append(((item.ref, level), point))
            for (key_a, a), (key_b, b) in zip(positions, positions[1:]):
                if key_a == key_b or not (_in_bbox(a, bbox) and _in_bbox(b, bbox)):
                    continue
                length = distance_m(a, b)
                if not 0 < length < 10_000:
                    continue
                self.nodes[key_a] = a
                self.nodes[key_b] = b
                start, end = (key_b, key_a) if reverse else (key_a, key_b)
                self.edges.append((start, end, length, profile, level, kind, crossing, int(one_way or reverse)))
                self.counts["strict_edge" if profile == 1 else "extended_only_edge"] += 1

    began = perf_counter()
    handler = Handler()
    handler.apply_file(str(pbf), locations=True)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=".osm-walk-", suffix=".sqlite", dir=target.parent)
    os.close(fd)
    temp = Path(temp_name)
    try:
        with closing(sqlite3.connect(temp)) as db, db:
            db.executescript("""
                CREATE TABLE meta (name TEXT PRIMARY KEY, value TEXT NOT NULL);
                CREATE TABLE nodes (id INTEGER PRIMARY KEY, lat REAL NOT NULL, lng REAL NOT NULL, layer INTEGER NOT NULL);
                CREATE VIRTUAL TABLE node_index USING rtree(id, min_lat, max_lat, min_lng, max_lng);
                CREATE TABLE edges (src INTEGER NOT NULL, dst INTEGER NOT NULL, length_m REAL NOT NULL,
                                    profile INTEGER NOT NULL, layer INTEGER NOT NULL, kind TEXT NOT NULL,
                                    crossing INTEGER NOT NULL, directed INTEGER NOT NULL);
                CREATE INDEX edges_src ON edges(src);
            """)
            identifiers = {key: index for index, key in enumerate(handler.nodes, start=1)}
            db.executemany("INSERT INTO nodes VALUES (?,?,?,?)", ((identifiers[key], *point, key[1])
                                                         for key, point in handler.nodes.items()))
            db.executemany("INSERT INTO node_index VALUES (?,?,?,?,?)", (
                (identifiers[key], point[0], point[0], point[1], point[1])
                for key, point in handler.nodes.items()))
            db.executemany("INSERT INTO edges VALUES (?,?,?,?,?,?,?,?)", (
                (identifiers[a], identifiers[b], length, profile, level, kind, crossing, directed)
                for a, b, length, profile, level, kind, crossing, directed in handler.edges))
            with pbf.open("rb") as source:
                pbf_digest = hashlib.file_digest(source, "sha256").hexdigest()
            meta = {"schema": SCHEMA, "pbf_sha256": pbf_digest,
                    "bbox": bbox, "nodes": len(handler.nodes), "edges": len(handler.edges),
                    "filters": {"strict": sorted(STRICT), "extended": sorted(EXTENDED)},
                    "counts": dict(handler.counts)}
            db.executemany("INSERT INTO meta VALUES (?,?)", ((key, json.dumps(value)) for key, value in meta.items()))
        os.replace(temp, target)
    finally:
        temp.unlink(missing_ok=True)
    return {"status": "built", "bytes": target.stat().st_size,
            "build_seconds": round(perf_counter() - began, 2), **meta}


@dataclass(frozen=True)
class Snap:
    node: int
    distance_m: float
    point: tuple[float, float]
    layer: int


class WalkGraph:
    def __init__(self, cache: Path) -> None:
        self.cache = cache
        self._regions: OrderedDict[tuple[Any, ...], tuple[dict[int, tuple[float, float]],
                         dict[int, list[tuple[int, float]]], set[int]]] = OrderedDict()
        with closing(sqlite3.connect(f"file:{cache.as_posix()}?mode=ro", uri=True)) as db:
            values = dict(db.execute("SELECT name,value FROM meta"))
        if json.loads(values["schema"]) != SCHEMA:
            raise ValueError("unsupported OSM walk cache schema")
        self.meta = {key: json.loads(value) for key, value in values.items()}

    def nearest(self, point: tuple[float, float], limit_m: float = MAX_ANCHOR_OFFSET_M) -> list[Snap]:
        if not (33 <= point[0] <= 39 and 124 <= point[1] <= 132) or not 0 < limit_m <= 40:
            raise ValueError("invalid WGS84 point or snap radius")
        lat_delta = limit_m / 110_540
        lng_delta = limit_m / (111_320 * math.cos(math.radians(point[0])))
        with closing(sqlite3.connect(f"file:{self.cache.as_posix()}?mode=ro", uri=True)) as db:
            rows = db.execute("""SELECT n.id,n.lat,n.lng,n.layer FROM node_index i JOIN nodes n ON n.id=i.id
                                 WHERE i.min_lat BETWEEN ? AND ? AND i.min_lng BETWEEN ? AND ?""",
                              (point[0]-lat_delta, point[0]+lat_delta,
                               point[1]-lng_delta, point[1]+lng_delta)).fetchall()
        options = [Snap(node, length, (lat, lng), layer) for node, lat, lng, layer in rows
                   if (length := distance_m(point, (lat, lng))) <= limit_m]
        return sorted(options, key=lambda snap: (snap.distance_m, snap.node))[:16]

    def _load(self, profile: str, origin: tuple[float, float], destination: tuple[float, float]
              ) -> tuple[dict[int, tuple[float, float]], dict[int, list[tuple[int, float]]], set[int], float]:
        if profile not in ("strict", "extended"):
            raise ValueError("unknown OSM walk profile")
        span = distance_m(origin, destination)
        padding = max(500.0, min(1200.0, span * 0.35))
        lat_pad = padding / 110_540
        lng_pad = padding / (111_320 * math.cos(math.radians((origin[0] + destination[0]) / 2)))
        # Round outward so repeated requests reuse an identical local graph.
        step = 0.002
        bounds = (math.floor((min(origin[0], destination[0])-lat_pad)/step)*step,
                  math.ceil((max(origin[0], destination[0])+lat_pad)/step)*step,
                  math.floor((min(origin[1], destination[1])-lng_pad)/step)*step,
                  math.ceil((max(origin[1], destination[1])+lng_pad)/step)*step)
        key = (profile, *bounds)
        if key in self._regions:
            self._regions.move_to_end(key)
            nodes, adjacency, participants = self._regions[key]
            return nodes, adjacency, participants, 0.0
        began = perf_counter()
        with closing(sqlite3.connect(f"file:{self.cache.as_posix()}?mode=ro", uri=True)) as db:
            nodes = {node: (lat, lng) for node, lat, lng in db.execute(
                """SELECT n.id,n.lat,n.lng FROM node_index i JOIN nodes n ON n.id=i.id
                   WHERE i.min_lat BETWEEN ? AND ? AND i.min_lng BETWEEN ? AND ?""",
                (bounds[0], bounds[1], bounds[2], bounds[3]))}
            query = """SELECT e.src,e.dst,e.length_m,e.directed,e.profile
                       FROM node_index i JOIN edges e ON e.src=i.id
                       WHERE i.min_lat BETWEEN ? AND ? AND i.min_lng BETWEEN ? AND ?"""
            adjacency: dict[int, list[tuple[int, float]]] = defaultdict(list)
            participants = set()
            for src, dst, length, directed, edge_profile in db.execute(
                    query, (bounds[0], bounds[1], bounds[2], bounds[3])):
                if dst not in nodes or (profile == "strict" and edge_profile != 1):
                    continue
                adjacency[src].append((dst, length))
                participants.update((src, dst))
                if not directed:
                    adjacency[dst].append((src, length))
        self._regions[key] = (nodes, adjacency, participants)
        if len(self._regions) > 3:
            self._regions.popitem(last=False)
        return nodes, adjacency, participants, perf_counter() - began

    def find(self, origin: tuple[float, float], destination: tuple[float, float], *,
             profile: str = "strict", max_search_nodes: int = 100_000) -> dict[str, Any]:
        """Return graph-only geometry; full access walk requires verified connectors."""
        began = perf_counter()
        if distance_m(origin, destination) > 3000:
            return {"status": "span_exceeds_local_graph_scope", "profile": profile, "walk_duration_min": None}
        starts, ends = self.nearest(origin), self.nearest(destination)
        if not starts or not ends:
            return {"status": "anchor_over_40m_or_absent", "profile": profile, "walk_duration_min": None}
        nodes, adjacency, allowed, load_s = self._load(profile, origin, destination)
        starts = [item for item in starts if item.node in allowed]
        ends = [item for item in ends if item.node in allowed]
        if not starts or not ends:
            return {"status": "profile_node_unavailable", "profile": profile, "walk_duration_min": None}
        if len({item.layer for item in starts}) > 1 or len({item.layer for item in ends}) > 1:
            return {"status": "ambiguous_anchor_layer", "profile": profile, "walk_duration_min": None}
        # Multiple nearby nodes can belong to different sidewalks/layers. Do
        # not jump between them: choose only one continuous in-graph pair.
        targets = {item.node: item for item in ends}
        queue = [(item.distance_m, item.node) for item in starts]
        heapq.heapify(queue)
        best = {item.node: item.distance_m for item in starts}
        previous: dict[int, int] = {}
        visited = set()
        finish = None
        while queue and len(visited) < max_search_nodes:
            cost, node = heapq.heappop(queue)
            if node in visited:
                continue
            visited.add(node)
            if node in targets:
                finish = node
                break
            for nxt, length in adjacency.get(node, ()):
                new_cost = cost + length
                if new_cost < best.get(nxt, float("inf")):
                    best[nxt] = new_cost
                    previous[nxt] = node
                    heapq.heappush(queue, (new_cost, nxt))
        if finish is None:
            return {"status": "search_budget_exceeded" if queue else "no_path_in_local_search_window",
                    "profile": profile, "visited_nodes": len(visited), "walk_duration_min": None}
        path = [finish]
        while path[-1] in previous:
            path.append(previous[path[-1]])
        path.reverse()
        start_offset = distance_m(origin, nodes[path[0]])
        end_offset = distance_m(destination, nodes[path[-1]])
        graph_length = sum(distance_m(nodes[a], nodes[b]) for a, b in zip(path, path[1:]))
        continuous = start_offset <= CONTINUITY_TOLERANCE_M and end_offset <= CONTINUITY_TOLERANCE_M
        return {"status": "continuous_graph_path" if continuous else "anchor_connector_unverified",
                "profile": profile, "source": "osm_self_computed", "path": [nodes[node] for node in path],
                "graph_distance_m": round(graph_length, 2),
                "full_walk_distance_m": round(graph_length, 2) if continuous else None,
                "endpoint_offset_m": [round(start_offset, 2), round(end_offset, 2)],
                "walk_duration_min": None, "visited_nodes": len(visited),
                "cold_load_ms": round(load_s * 1000, 2),
                "search_ms": round((perf_counter() - began) * 1000, 2)}


def default_cache() -> Path:
    configured = os.environ.get("OSM_WALK_GRAPH_CACHE")
    return Path(configured) if configured else Path(__file__).resolve().parents[3] / "output" / "open_data" / "osm_walk_seoul_v1.sqlite"


def citydata_geometry(path: list[tuple[float, float]]) -> dict[str, Any]:
    """Intersect an OSM reference line with existing polygons; no fresh P evidence."""
    from api.services.route_walk_population import _crossings
    from api.services.seoul_areas import classify_areas, load_catalog

    areas = load_catalog().areas
    observed = 0.0
    losses: Counter[str] = Counter()
    total = 0.0
    codes = set()
    for a, b in zip(path, path[1:]):
        length = distance_m(a, b)
        total += length
        cuts = _crossings(a, b, areas)
        for left, right in zip(cuts, cuts[1:]):
            fraction = right - left
            if fraction <= 0:
                continue
            center = (a[0] + (b[0] - a[0]) * (left + right) / 2,
                      a[1] + (b[1] - a[1]) * (left + right) / 2)
            classification = classify_areas(*center, areas, boundary_margin_m=0)
            matches = classification.auto_areas
            if len(matches) == 1:
                observed += length * fraction
                codes.add(matches[0].code)
            else:
                label = "overlap" if len(matches) > 1 else "boundary" if classification.near_boundary else "outside"
                losses[label] += length * fraction
    return {"scope": "osm_graph_reference_only", "graph_distance_m": round(total, 2),
            "single_area_geometry_m": round(observed, 2),
            "single_area_geometry_rate": round(observed / total, 4) if total else None,
            "loss_m": {key: round(losses[key], 2) for key in ("outside", "overlap", "boundary")},
            "area_codes": sorted(codes), "fresh_observation_rate": None}
