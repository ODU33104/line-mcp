"""Streamable HTTP transport with mandatory Bearer-token auth.

Why: phone AI apps (e.g. Claude on iOS/Android) render MCP Apps UIs, but
they can only reach *remote* MCP servers over HTTPS — a stdio server or a
localhost port on your PC is unreachable from the phone. `line-mcp serve
--http` exposes the same server over Streamable HTTP so it can be put
behind an HTTPS tunnel (see docs/remote-phone.md) and added as a custom
connector from Claude on web/desktop; the connector then shows up in the
phone app and `line_dashboard` renders the bundled LINE-style UI there.

Security: this endpoint is full access to the user's LINE account, so a
Bearer token is mandatory. A fresh token is generated per run unless one
is supplied (--token / LINE_MCP_HTTP_TOKEN); comparison is constant-time;
missing/wrong tokens get 401 before any MCP handling. Binding defaults to
127.0.0.1 — the tunnel, not this process, faces the internet.
"""

from __future__ import annotations

import json
import secrets


def generate_token() -> str:
    """A fresh URL-safe bearer token (256 bits)."""
    return secrets.token_urlsafe(32)


def token_ok(header_value: str | None, expected: str) -> bool:
    """Constant-time check of an Authorization header against the token."""
    if not header_value or not expected:
        return False
    scheme, _, presented = header_value.partition(" ")
    if scheme.lower() != "bearer" or not presented:
        return False
    return secrets.compare_digest(presented.strip(), expected)


class BearerAuthMiddleware:
    """Pure-ASGI middleware: 401 unless `Authorization: Bearer <token>`."""

    def __init__(self, app, token: str):
        if not token:
            raise ValueError("Bearer token must not be empty")
        self.app = app
        self.token = token

    async def __call__(self, scope, receive, send):
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return
        header = None
        for name, value in scope.get("headers", []):
            if name.lower() == b"authorization":
                header = value.decode("latin-1")
                break
        if not token_ok(header, self.token):
            body = json.dumps(
                {"error": "unauthorized",
                 "detail": "Authorization: Bearer <token> required"}
            ).encode()
            await send({
                "type": "http.response.start",
                "status": 401,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                    (b"www-authenticate", b'Bearer realm="line-mcp"'),
                ],
            })
            await send({"type": "http.response.body", "body": body})
            return
        await self.app(scope, receive, send)


def build_app(mcp, token: str, host: str = "127.0.0.1", port: int = 8765,
              allowed_hosts: list[str] | None = None):
    """Wrap FastMCP's Streamable HTTP ASGI app in Bearer auth.

    `allowed_hosts` extends the SDK's DNS-rebinding allowlist — pass your
    tunnel hostname (e.g. `line.example.com`) or requests arriving through
    the tunnel are rejected for their Host header.
    """
    mcp.settings.host = host
    mcp.settings.port = port
    if allowed_hosts:
        security = mcp.settings.transport_security
        if security is not None:
            for h in allowed_hosts:
                if h not in security.allowed_hosts:
                    security.allowed_hosts.append(h)
                origin = f"https://{h}"
                if origin not in security.allowed_origins:
                    security.allowed_origins.append(origin)
    return BearerAuthMiddleware(mcp.streamable_http_app(), token)


def serve_http(mcp, host: str = "127.0.0.1", port: int = 8765,
               token: str | None = None,
               allowed_hosts: list[str] | None = None) -> str:
    """Run the HTTP server (blocking). Returns the token actually used."""
    import uvicorn

    token = token or generate_token()
    app = build_app(mcp, token, host=host, port=port,
                    allowed_hosts=allowed_hosts)
    path = mcp.settings.streamable_http_path
    print(f"line-mcp Streamable HTTP: http://{host}:{port}{path}", flush=True)
    print(f"Bearer token (shown once — keep it secret): {token}", flush=True)
    print("⚠ このエンドポイントはLINEアカウントへのフルアクセスです。"
          "URLとトークンを漏らさず、使わないときは Ctrl+C で止めてください。"
          "スマホから使う手順と警告: docs/remote-phone.md", flush=True)
    uvicorn.run(app, host=host, port=port, log_level="info")
    return token
