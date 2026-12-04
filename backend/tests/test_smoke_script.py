"""`scripts/smoke_test.py`가 승인제 서버에서 계정을 남기지 않고 통과하는지 (서버 없이, 응답을 흉내 낸다)."""

from __future__ import annotations

import importlib.util
import json
import sys
from pathlib import Path
from typing import Any

SCRIPT = Path(__file__).resolve().parents[2] / "scripts" / "smoke_test.py"


def _load():
    spec = importlib.util.spec_from_file_location("pz_smoke_test_script", SCRIPT)
    assert spec and spec.loader
    module = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = module
    spec.loader.exec_module(module)
    return module


smoke = _load()


class FakeClient:
    is_https = True

    def __init__(self, routes: dict[tuple[str, str], tuple[int, Any]]) -> None:
        self.routes = routes
        self.calls: list[tuple[str, str]] = []
        self.cookies: dict[str, str] = {}
        self.csrf: str | None = None
        self.last_set_cookie: list[str] = []

    def request(self, method: str, path: str, body: Any = None, headers: Any = None) -> Any:
        self.calls.append((method, path))
        status, data = self.routes.get((method, path), (404, {"code": "not_found"}))
        raw = data if isinstance(data, bytes) else json.dumps(data).encode()
        hdrs = (
            {"Content-Type": "text/html", "Strict-Transport-Security": "max-age=300"} if path == "/" else {}
        )
        return smoke.Response(status, hdrs, raw)


BASE_ROUTES = {
    ("GET", "/healthz?deep=true"): (200, {"status": "ok", "checks": {"postgres": "ok"}}),
    ("GET", "/"): (200, b"<html></html>"),
    ("GET", "/v1/auth/config"): (200, {"allow_register": True, "invite_required": False}),
}


def _run(routes: dict, capsys) -> tuple[int, Any, FakeClient, str]:
    s = smoke.Smoke(smoke.parse_args(["--base-url", "https://example.test", "--health-wait", "0"]))
    s.client = FakeClient(routes)
    code = s.main()
    return code, s, s.client, capsys.readouterr().out


def test_approval_server_skips_signup(capsys):
    routes = dict(BASE_ROUTES)
    routes[("GET", "/v1/auth/providers")] = (200, {"signup_open": True, "requires_approval": True})
    code, s, client, out = _run(routes, capsys)
    assert code == 0, out
    assert ("POST", "/v1/auth/register") not in client.calls
    assert s.failures == 0 and not s.registered
    assert "승인제 서버" in out


def test_register_202_is_warning_not_failure(capsys):
    """설정은 못 읽었는데 가입이 승인 대기(202)로 돌아오면 실패가 아니라 주의로 남기고 멈춘다."""
    routes = dict(BASE_ROUTES)
    routes[("POST", "/v1/auth/register")] = (202, {"status": "pending", "username": "x"})
    code, s, client, out = _run(routes, capsys)
    assert code == 0, out
    assert s.pending_account and s.warnings == 1
    assert ("POST", "/v1/contacts") not in client.calls
    assert ("DELETE", "/v1/auth/me") not in client.calls
    assert s.username in out


def test_open_server_still_registers(capsys):
    routes = dict(BASE_ROUTES)
    routes[("GET", "/v1/auth/providers")] = (200, {"signup_open": True, "requires_approval": False})
    routes[("POST", "/v1/auth/register")] = (403, {"code": "forbidden", "message": "x"})
    code, s, client, _ = _run(routes, capsys)
    assert ("POST", "/v1/auth/register") in client.calls
    assert code == 1 and s.failures == 1
