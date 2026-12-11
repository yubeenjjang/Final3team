"""Offline location/proximity checks; no sensor is promoted to crowd coverage."""
import importlib.util
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
spec = importlib.util.spec_from_file_location("sdot_offline_audit", ROOT / "output/step09_1d3_sdot_audit.py")
assert spec and spec.loader
import sys
audit_module = importlib.util.module_from_spec(spec)
sys.modules[spec.name] = audit_module
spec.loader.exec_module(audit_module)


def test_public_location_file_counts_and_no_inferred_observation():
    result = audit_module.audit()
    assert result["valid_unique_sensors"] == 134
    assert result["rejected_rows"] == {}
    assert sum(result["sensor_area_counts"].values()) == 134
    assert result["sensor_area_counts"] == {
        "single_area_inside": 41,
        "overlapping_areas": 5,
        "boundary_ambiguous": 16,
        "outside_121_areas": 72,
    }
    assert result["additional_observed_walk_m"] is None


def test_mock_polyline_proximity_is_reference_only():
    sensor = audit_module.Sensor("mock", 37.5, 127.0)
    path = [(37.5, 126.999), (37.5, 127.001)]
    assert audit_module.point_to_path_m(sensor, path) == 0
    assert audit_module.proximity_counts([sensor], path) == {
        "within_50_m": 1, "within_100_m": 1, "within_200_m": 1,
    }
    assert audit_module.point_to_path_m(sensor, [(37.5, 127.0)]) is None
