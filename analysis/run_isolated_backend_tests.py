"""Run pytest with test-only mock defaults and outbound TCP blocked.

This process does not load or modify the repository .env. Explicit test
monkeypatches may still choose a provider, but any TCP connection fails closed.
"""

import os
import socket
import sys

os.environ.update({
    "FESTIVAL_DATA": "mock",
    "AUTH_PROVIDER": "mock",
    "ROUTE_PROVIDER": "mock",
    "ROUTE_STORE": "memory",
    "CROWD_PROVIDER": "mock",
    "ROAD_TRAFFIC_PROVIDER": "mock",
    "FACILITIES_PROVIDER": "mock",
    "WEATHER_PROVIDER": "mock",
    "NOTICES_PROVIDER": "mock",
    "TRANSIT_PROVIDER": "mock",
    "VISIT_FORECAST_PROVIDER": "mock",
    "BUS_CROWD_PROVIDER": "mock",
    "ASSISTANT_PROVIDER": "mock",
    "TRAFFIC_INCIDENT_PROVIDER": "mock",
    "UTIC_ENABLED": "false",
    "REDIS_URL": "",
})
for key in ("TEST_DB_URL", "TEST_DB_APP_URL", "DATABASE_URL"):
    os.environ.pop(key, None)

_connect = socket.socket.connect
_connect_ex = socket.socket.connect_ex


def _guarded_connect(self, address):
    if self.family in (socket.AF_INET, socket.AF_INET6):
        raise OSError("isolated pytest: TCP connection blocked")
    return _connect(self, address)


def _guarded_connect_ex(self, address):
    if self.family in (socket.AF_INET, socket.AF_INET6):
        raise OSError("isolated pytest: TCP connection blocked")
    return _connect_ex(self, address)


socket.socket.connect = _guarded_connect
socket.socket.connect_ex = _guarded_connect_ex

import pytest  # noqa: E402

raise SystemExit(pytest.main(sys.argv[1:]))
