"""W69 DEMO-TC-10: HTTP 200 + 본문 코드별로 성공 오판이 없는지, 서버·인증·자료 없음이 구분되는지."""
import asyncio
import json
import os

import httpx2
import pytest

from test_seoul_crowd import _FESTIVAL, _service, defaults, write_mappings  # noqa: F401


def _run(code, wrap):
    calls = 0

    def send(request):
        nonlocal calls
        calls += 1
        body = {"RESULT": {"RESULT.CODE": code}} if wrap else {"RESULT.CODE": code, "RESULT.MESSAGE": "x"}
        return httpx2.Response(200, json=body)

    r = asyncio.run(_service(send).get_crowd(_FESTIVAL))
    return r, calls


@pytest.mark.parametrize("wrap", [True, False])
@pytest.mark.parametrize("code", ["ERROR-500", "ERROR-600", "INFO-100", "INFO-200", "INFO-999"])
def test_w69_never_success(code, wrap):
    r, calls = _run(code, wrap)
    assert r.status == "unavailable" and r.areas == [] and r.observed_at is None and r.error is not None
    with open(os.environ["W69_CODES_OUT"], "a") as f:
        f.write(json.dumps({"code": code, "wrap": wrap, "calls": calls, "error": r.error.model_dump()}, ensure_ascii=False) + "\n")
