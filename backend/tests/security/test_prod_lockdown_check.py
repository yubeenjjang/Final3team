"""Local-only checks for the production lockdown probe's PASS criteria."""

import json
import sys

import pytest

from tests.security import prod_lockdown_check as probe


def _args(monkeypatch, *, admin=True):
    args = ["probe", "--api", "http://127.0.0.1:18000", "--web", "http://127.0.0.1:13000",
            "--member-email", "member@example.test"]
    if admin:
        args += ["--admin-email", "admin@example.test"]
    monkeypatch.setattr(sys, "argv", args)
    monkeypatch.setenv("MEMBER_PW", "fixture-only")
    monkeypatch.setenv("ADMIN_PW", "fixture-only")


def test_admin_identity_is_required_before_any_request(monkeypatch):
    _args(monkeypatch, admin=False)
    monkeypatch.setattr(probe, "call", lambda *a, **k: pytest.fail("unexpected request"))
    with pytest.raises(SystemExit) as caught:
        probe.main()
    assert caught.value.code == 2


def test_admin_password_is_required_before_any_request(monkeypatch):
    _args(monkeypatch)
    monkeypatch.delenv("ADMIN_PW")
    monkeypatch.setattr(probe, "call", lambda *a, **k: pytest.fail("unexpected request"))
    with pytest.raises(SystemExit) as caught:
        probe.main()
    assert caught.value.code == 2


@pytest.mark.parametrize(("admin_code", "login_html", "routes", "expected"), [
    ("HEALING_LAB_DISABLED", "<input name='email' value=''>", True, "PASS"),
    ("OTHER_CODE", "<input name='email' value=''>", True, "FAIL"),
    ("HEALING_LAB_DISABLED", "<input name='email' value='prefilled'>", True, "FAIL"),
    ("HEALING_LAB_DISABLED", "<input name='email' value=''>", False, "FAIL"),
])
def test_pass_requires_admin_block_and_nonempty_method_path_checks(
    monkeypatch, capsys, admin_code, login_html, routes, expected,
):
    _args(monkeypatch)

    def fake_call(method, url, *, token=None, body=None):
        if url.endswith("/api/v1/auth/login"):
            return 200, json.dumps({"access_token": "admin" if body["email"].startswith("admin") else "member"})
        if url.endswith("/admin/login"):
            return 200, login_html
        if url.endswith("/openapi.json"):
            paths = {"/api/v1/admin/check": {"get": {}, "post": {}}} if routes else {}
            return 200, json.dumps({"paths": paths})
        if url.endswith("/api/v1/admin/operations/runs"):
            if token == "admin":
                return 403, json.dumps({"error": {"code": admin_code}})
            return 401, json.dumps({"error": {"code": "UNAUTHORIZED"}})
        if url.endswith("/api/v1/admin/check"):
            code = 403 if token == "member" else 401
            return code, json.dumps({"error": {"code": "FORBIDDEN" if token else "UNAUTHORIZED"}})
        pytest.fail("unexpected request")

    monkeypatch.setattr(probe, "call", fake_call)
    assert probe.main() == (0 if expected == "PASS" else 1)
    result = json.loads(capsys.readouterr().out)
    assert result["result"] == expected
    assert result["b2_5_admin_api"]["method_path_checks"] == (2 if routes else 0)
    assert result["b2_5_admin_api"]["requests"] == (4 if routes else 0)
    assert "admin" in result["b2_4_healing_lab"]


def test_plain_http_is_refused_for_public_hosts(monkeypatch):
    _args(monkeypatch)
    monkeypatch.setattr(sys, "argv", ["http://public.example.test" if a.endswith(":18000") else a for a in sys.argv])
    monkeypatch.setattr(probe, "call", lambda *a, **k: pytest.fail("unexpected request"))
    with pytest.raises(SystemExit) as caught:
        probe.main()
    assert caught.value.code == 2


@pytest.mark.parametrize("open_method", ["GET", "POST"])
def test_writes_stop_at_the_first_open_route(monkeypatch, capsys, tmp_path, open_method):
    """막히지 않은 API가 나오면 그 뒤의 쓰기 API는 부르지 않는다. API 문서는 파일로 받는다."""
    document = tmp_path / "openapi.json"
    document.write_text(json.dumps({"paths": {
        "/api/v1/admin/a": {"post": {}}, "/api/v1/admin/b": {"delete": {}, "get": {}},
    }}))
    _args(monkeypatch)
    monkeypatch.setattr(sys, "argv", [*sys.argv, "--openapi-file", str(document)])
    methods = []

    def fake_call(method, url, *, token=None, body=None):
        if url.endswith("/api/v1/auth/login"):
            return 200, json.dumps({"access_token": "admin" if body["email"].startswith("admin") else "member"})
        if url.endswith("/admin/login"):
            return 200, "<input name='email' value=''>"
        if url.endswith("/operations/runs"):
            code = "HEALING_LAB_DISABLED" if token else "UNAUTHORIZED"
            return (403 if token else 401), json.dumps({"error": {"code": code}})
        assert "/api/v1/admin/" in url, "서버의 API 문서를 부르지 않아야 한다"
        methods.append(method)
        return (200 if method == open_method else 403 if token else 401), "{}"

    monkeypatch.setattr(probe, "call", fake_call)
    assert probe.main() == 1
    checks = json.loads(capsys.readouterr().out)["b2_5_admin_api"]
    assert methods == (["GET"] * 2 if open_method == "GET" else ["GET"] * 2 + ["POST"] * 2)
    assert checks["not_checked"] == (2 if open_method == "GET" else 1)
    assert checks["route_source"] == "file"
