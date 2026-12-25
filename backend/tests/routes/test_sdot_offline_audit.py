"""Offline location/proximity checks; no sensor is promoted to crowd coverage."""
import importlib.util
from pathlib import Path
import sys

import pytest


@pytest.fixture(scope="module")
def audit_module():
    path = Path(__file__).resolve().parents[3] / "output/step09_1d3_sdot_audit.py"
    if not path.is_file():
        pytest.skip("Offline S-DoT audit requires output/step09_1d3_sdot_audit.py")
    spec = importlib.util.spec_from_file_location("sdot_offline_audit", path)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    with pytest.MonkeyPatch.context() as patch:
        patch.setitem(sys.modules, spec.name, module)
        spec.loader.exec_module(module)
        yield module

def test_public_location_file_counts_and_no_inferred_observation(audit_module):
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


def test_mock_polyline_proximity_is_reference_only(audit_module):
    sensor = audit_module.Sensor("mock", 37.5, 127.0)
    path = [(37.5, 126.999), (37.5, 127.001)]
    assert audit_module.point_to_path_m(sensor, path) == 0
    assert audit_module.proximity_counts([sensor], path) == {
        "within_50_m": 1, "within_100_m": 1, "within_200_m": 1,
    }
    assert audit_module.point_to_path_m(sensor, [(37.5, 127.0)]) is None
