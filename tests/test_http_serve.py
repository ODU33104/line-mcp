"""Streamable HTTP transport: Bearer auth is mandatory, 401 otherwise."""

import asyncio
import json

from line_mcp.http_serve import (
    BearerAuthMiddleware,
    build_app,
    generate_token,
    token_ok,
)


def _call(app, headers):
    sent = []

    async def receive():
        return {"type": "http.request", "body": b""}

    async def send(msg):
        sent.append(msg)

    scope = {"type": "http", "method": "POST", "path": "/mcp",
             "headers": [(k.lower().encode(), v.encode()) for k, v in headers]}
    asyncio.run(app(scope, receive, send))
    return sent


def _ok_app():
    async def app(scope, receive, send):
        await send({"type": "http.response.start", "status": 200,
                    "headers": [(b"content-type", b"text/plain")]})
        await send({"type": "http.response.body", "body": b"ok"})
    return app


def test_token_generation_is_long_and_unique():
    a, b = generate_token(), generate_token()
    assert len(a) >= 32 and a != b


def test_token_ok():
    assert token_ok("Bearer abc123", "abc123")
    assert token_ok("bearer abc123", "abc123")
    assert not token_ok("Bearer wrong", "abc123")
    assert not token_ok("abc123", "abc123")
    assert not token_ok(None, "abc123")
    assert not token_ok("", "abc123")
    assert not token_ok("Bearer abc123", "")


def test_missing_or_wrong_token_gets_401():
    app = BearerAuthMiddleware(_ok_app(), "secret-token")
    for headers in ([], [("Authorization", "Bearer nope")],
                    [("Authorization", "Basic secret-token")]):
        sent = _call(app, headers)
        assert sent[0]["status"] == 401
        assert json.loads(sent[1]["body"])["error"] == "unauthorized"
        assert (b"www-authenticate", b'Bearer realm="line-mcp"') in sent[0]["headers"]


def test_correct_token_passes_through():
    app = BearerAuthMiddleware(_ok_app(), "secret-token")
    sent = _call(app, [("Authorization", "Bearer secret-token")])
    assert sent[0]["status"] == 200
    assert sent[1]["body"] == b"ok"


def test_empty_token_rejected():
    try:
        BearerAuthMiddleware(_ok_app(), "")
    except ValueError:
        pass
    else:
        raise AssertionError("empty token must raise")


def test_build_app_wraps_fastmcp_and_extends_allowed_hosts():
    from line_mcp.server import mcp

    app = build_app(mcp, "tok", host="127.0.0.1", port=8765,
                    allowed_hosts=["line.example.com"])
    assert isinstance(app, BearerAuthMiddleware)
    assert mcp.settings.host == "127.0.0.1"
    assert mcp.settings.port == 8765
    security = mcp.settings.transport_security
    assert "line.example.com" in security.allowed_hosts
    assert "https://line.example.com" in security.allowed_origins
    # And auth still gates the real MCP app.
    sent = _call(app, [])
    assert sent[0]["status"] == 401
