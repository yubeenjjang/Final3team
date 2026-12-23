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
