"""Offline graph semantics: access tags, layers, continuity, no inferred time."""
import json
import sqlite3

from api.services.osm_walk_graph import WalkGraph, _way_class, citydata_geometry, default_cache


def _cache(path):
    db = sqlite3.connect(path)
    db.executescript("""
        CREATE TABLE meta (name TEXT PRIMARY KEY, value TEXT NOT NULL);
        CREATE TABLE nodes (id INTEGER PRIMARY KEY, lat REAL, lng REAL, layer INTEGER);
        CREATE VIRTUAL TABLE node_index USING rtree(id, min_lat, max_lat, min_lng, max_lng);
        CREATE TABLE edges (src INTEGER, dst INTEGER, length_m REAL, profile INTEGER,
                            layer INTEGER, kind TEXT, crossing INTEGER, directed INTEGER);
    """)
    nodes = [(1, 37.5, 127.0, 0), (2, 37.5, 127.001, 0),
             (3, 37.5, 127.002, 0), (4, 37.5, 127.003, 0),
             (5, 37.5, 127.001, 1), (6, 37.5, 127.0015, 1)]
    db.executemany("INSERT INTO nodes VALUES (?,?,?,?)", nodes)
    db.executemany("INSERT INTO node_index VALUES (?,?,?,?,?)",
                   ((node, lat, lat, lng, lng) for node, lat, lng, _layer in nodes))
    db.executemany("INSERT INTO edges VALUES (?,?,?,?,?,?,?,?)", [
        (1, 2, 88, 1, 0, "footway", 0, 0),
        (2, 3, 88, 1, 0, "footway", 1, 0),
        (3, 4, 88, 2, 0, "residential", 0, 0),
        (5, 6, 44, 1, 1, "footway", 0, 0),
    ])
    db.execute("INSERT INTO meta VALUES (?,?)", ("schema", json.dumps(1)))
    db.commit()
    db.close()


def test_walk_permissions_and_grade_are_conservative():
    assert _way_class({"highway": "footway", "foot": "no"}) is None
    assert _way_class({"highway": "residential", "access": "private"}) is None
    assert _way_class({"highway": "motorway"}) is None
    assert _way_class({"highway": "footway", "bridge": "yes"}) == (1, 1)
    assert _way_class({"highway": "footway", "tunnel": "yes"}) == (1, -1)
    assert _way_class({"highway": "footway", "layer": "bad"}) is None


def test_default_cache_matches_offline_builder_name(monkeypatch):
    monkeypatch.delenv("OSM_WALK_GRAPH_CACHE", raising=False)
    assert default_cache().name == "osm_walk_seoul_v1.sqlite"


def test_graph_distance_requires_continuous_endpoints_and_same_layer(tmp_path):
    path = tmp_path / "graph.sqlite"
    _cache(path)
    graph = WalkGraph(path)
    a, b, c, d = (37.5, 127.0), (37.5, 127.001), (37.5, 127.002), (37.5, 127.003)
    result = graph.find(a, c, profile="strict")
    assert result["status"] == "continuous_graph_path"
    assert 170 < result["full_walk_distance_m"] < 180
    assert result["walk_duration_min"] is None
    assert graph.find(a, d, profile="strict")["status"] == "profile_node_unavailable"
    assert graph.find(a, d, profile="extended")["status"] == "continuous_graph_path"
    assert graph.find(a, b, profile="strict")["status"] == "ambiguous_anchor_layer"
    shifted = graph.find((37.50008, 127.0), c, profile="strict")
    assert shifted["status"] == "anchor_connector_unverified"
    assert shifted["full_walk_distance_m"] is None
    assert graph.find((37.51, 127.0), c)["status"] == "anchor_over_40m_or_absent"
    assert result["cold_load_ms"] >= 0
    assert graph.find(a, c, profile="strict")["cold_load_ms"] == 0
    area = citydata_geometry(result["path"])
    assert area["scope"] == "osm_graph_reference_only"
    assert area["fresh_observation_rate"] is None
