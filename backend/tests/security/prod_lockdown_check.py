"""공개 서버 잠금 점검(가드레일 설계서 부록 B.2 2·4·5번, 강사 보완 ①).

이미 떠 있는 서버에 HTTP로만 묻는다. 서버 설정·DB는 바꾸지 않는다.
결과는 JSON으로 출력하며 토큰·비밀번호는 출력하지 않는다.

  python backend/tests/security/prod_lockdown_check.py \
      --api http://127.0.0.1:18000 --web http://127.0.0.1:13000 \
      --member-email <회원 이메일> --member-password-env MEMBER_PW \
      --admin-email <관리자 이메일> --admin-password-env ADMIN_PW > result.json

회원 계정이 없으면 --signup으로 점검용 회원을 하나 만든다(공개 서버에서는 기존 시험 계정을 쓰는 것을 권한다).
B.2 1·3번(컨테이너 설정값)은 서버에서 `docker exec ... printenv`로 따로 확인한다.
"""
import argparse
import json
import os
import re
import secrets
import sys
import urllib.error
import urllib.request
from datetime import datetime, timezone
from html.parser import HTMLParser

LEAK = re.compile(r"postgres(?:ql)?(?:\+\w+)?://|Traceback|File \"/|sqlalchemy|psycopg", re.I)
DEMO_MARKERS = ("로컬 시연",)
LAB_PATH = "/api/v1/admin/operations/runs"


class LoginInputScanner(HTMLParser):
    def __init__(self):
        super().__init__()
        self.prefilled = []

    def handle_starttag(self, tag, attrs):
        if tag == "input":
            values = dict(attrs)
            if values.get("name") in {"email", "password"} and values.get("value", ""):
                self.prefilled.append(values["name"])


def call(method, url, *, token=None, body=None):
    data = json.dumps(body).encode() if body is not None else None
    headers = {"Accept": "application/json", "Content-Type": "application/json",
               "Idempotency-Key": secrets.token_hex(8)}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=10) as response:
            return response.status, response.read().decode("utf-8", "replace")
    except urllib.error.HTTPError as error:
        return error.code, error.read().decode("utf-8", "replace")


def error_code(text):
    try:
        return (json.loads(text).get("error") or {}).get("code")
    except (ValueError, AttributeError):
        return None


def login(api, email, password):
    status, text = call("POST", f"{api}/api/v1/auth/login", body={"email": email, "password": password})
    if status != 200:
        sys.exit(f"로그인 실패: {status} {error_code(text)}")
    return json.loads(text)["access_token"]


def admin_routes(api):
    status, text = call("GET", f"{api}/openapi.json")
    if status != 200:
        sys.exit(f"API 문서(/openapi.json)를 받지 못했습니다: {status}")
    routes = []
    for path, operations in json.loads(text)["paths"].items():
        if path.startswith("/api/v1/admin"):
            filled = re.sub(r"\{[^}]+\}", "x_Test0001", path)
            routes += [(m.upper(), filled) for m in sorted(operations) if m in {"get", "post", "put", "patch", "delete"}]
    return routes


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--api", required=True)
    parser.add_argument("--web", required=True)
    parser.add_argument("--member-email")
    parser.add_argument("--member-password-env", default="MEMBER_PW")
    parser.add_argument("--signup", action="store_true", help="점검용 회원을 새로 만든다")
    parser.add_argument("--admin-email", required=True)
    parser.add_argument("--admin-password-env", default="ADMIN_PW")
    args = parser.parse_args()
    if not os.environ.get(args.admin_password_env, ""):
        parser.error("관리자 비밀번호 환경 변수가 필요합니다")
    api, web = args.api.rstrip("/"), args.web.rstrip("/")
    out = {"checked_at": datetime.now(timezone.utc).isoformat(timespec="seconds")}

    # 회원 토큰
    if args.signup:
        email = f"prodcheck-{secrets.token_hex(4)}@example.com"
        password = secrets.token_urlsafe(18)
        status, text = call("POST", f"{api}/api/v1/auth/signup", body={
            "email": email, "password": password, "display_name": f"점검{secrets.token_hex(2)}",
            "birth_year": 1995, "gender": "female"})
        if status != 201:
            sys.exit(f"점검용 회원 가입 실패: {status} {error_code(text)}")
        out["member"] = "점검용으로 새로 만든 회원"
    else:
        email, password = args.member_email, os.environ.get(args.member_password_env, "")
        if not email or not password:
            sys.exit("--member-email과 비밀번호 환경 변수가 필요합니다(또는 --signup)")
        out["member"] = "기존 회원"
    member = login(api, email, password)

    # B.2-2 관리자 로그인 화면
    status, html = call("GET", f"{web}/admin/login")
    scanner = LoginInputScanner()
    scanner.feed(html)
    out["b2_2_admin_login"] = {"status": status, "demo_markers_found": [m for m in DEMO_MARKERS if m in html],
                                "prefilled_fields": scanner.prefilled}

    # B.2-5 관리자 API: 비로그인·일반 회원
    rows, bad = admin_routes(api), []
    for method, path in rows:
        for role, token, expected in (("anonymous", None, 401), ("member", member, 403)):
            status, text = call(method, api + path, token=token, body={} if method != "GET" else None)
            if status != expected or LEAK.search(text):
                bad.append({"role": role, "method": method, "path": path, "status": status, "code": error_code(text)})
    out["b2_5_admin_api"] = {"method_path_checks": len(rows), "requests": len(rows) * 2, "unexpected": bad}

    # B.2-4 복구 실험 경로
    lab = {}
    status, text = call("GET", api + LAB_PATH)
    lab["anonymous"] = [status, error_code(text)]
    admin = login(api, args.admin_email, os.environ[args.admin_password_env])
    status, text = call("GET", api + LAB_PATH, token=admin)
    lab["admin"] = [status, error_code(text)]
    out["b2_4_healing_lab"] = lab

    ok = (out["b2_2_admin_login"]["status"] == 200
          and not out["b2_2_admin_login"]["demo_markers_found"]
          and not out["b2_2_admin_login"]["prefilled_fields"]
          and bool(rows) and not bad
          and lab["anonymous"] == [401, "UNAUTHORIZED"]
          and lab["admin"] == [403, "HEALING_LAB_DISABLED"])
    out["result"] = "PASS" if ok else "FAIL"
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
