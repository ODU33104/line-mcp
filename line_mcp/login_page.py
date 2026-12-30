"""A big, readable local login page for the QR + PIN flow.

The QR must be shown on a *separate* screen and scanned directly with the
phone's LINE camera (LINE blocks image import, and a phone cannot scan its
own screen). This page is served on 127.0.0.1 only, behind a one-time token
in the URL, with a countdown to QR expiry and the PIN once scanned. Nothing
leaves the machine; the server stops when login finishes and no QR image or
log is left on disk.
"""

from __future__ import annotations

import base64
import json
import secrets
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

QR_TTL_SECONDS = 180  # LINE QR codes last about 2-3 minutes; flow refreshes

_PAGE = """<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LINEログイン — line-mcp</title>
<style>
 body{font-family:system-ui,sans-serif;margin:0;display:flex;min-height:100vh;
  align-items:center;justify-content:center;background:#f4fbf6;color:#14231a}
 main{text-align:center;padding:24px;max-width:560px}
 h1{font-size:28px} img{width:min(80vw,420px);height:auto;background:#fff;
  padding:16px;border-radius:16px;box-shadow:0 4px 24px rgba(0,0,0,.12)}
 .pin{font-size:56px;font-weight:700;letter-spacing:.2em}
 .muted{color:#5a6b60} #count{font-variant-numeric:tabular-nums;font-weight:600}
</style></head><body><main>
<h1>LINEログイン</h1>
<p>スマホのLINEで <b>ホーム → QRスキャナー</b> を開き、<br>
この画面のQRを<b>直接</b>スキャンしてください。<br>
<span class="muted">（QR画像の読み取りはLINE側でブロックされます。同じスマホ画面のQRは読めません）</span></p>
<div id="qr"></div>
<p>QRの有効期限まで <span id="count">--</span> 秒
<span class="muted">（切れても新しいQRが自動で出ます）</span></p>
<div id="pin"></div>
<p id="state" class="muted">QRを待っています…</p>
</main><script>
const token = new URLSearchParams(location.search).get("token");
let expiresAt = null;
async function poll(){
  try{
    const r = await fetch("/status.json?token=" + encodeURIComponent(token));
    const s = await r.json();
    if(s.qr_png_b64){
      document.getElementById("qr").innerHTML =
        '<img alt="LINE login QR" src="data:image/png;base64,' + s.qr_png_b64 + '">';
      expiresAt = Date.now() + s.qr_expires_in_seconds * 1000;
    }
    document.getElementById("pin").innerHTML = s.pin
      ? '<p>スマホにこのPINを入力してください</p><div class="pin">' + s.pin + "</div>" : "";
    document.getElementById("state").textContent =
      s.state === "done" ? "ログイン完了。この画面は閉じてOKです。" :
      s.state === "failed" ? "ログイン失敗: " + (s.error || "") :
      s.state === "waiting_for_pin" ? "スキャン済み。PINを入力してください。" :
      "スキャン待ち…";
    if(s.state === "done" || s.state === "failed") return;
  }catch(e){}
  setTimeout(poll, 1000);
}
setInterval(() => {
  if(expiresAt) document.getElementById("count").textContent =
    Math.max(0, Math.round((expiresAt - Date.now()) / 1000));
}, 250);
poll();
</script></body></html>
"""


def qr_expires_in(generated_at: float | None, *, now: float | None = None) -> int:
    if not generated_at:
        return QR_TTL_SECONDS
    return max(0, int(QR_TTL_SECONDS - ((now or time.time()) - generated_at)))


class LoginPageServer:
    """Serves the login page for a LoginFlow on 127.0.0.1 with a token."""

    def __init__(self, flow, *, port: int = 0) -> None:
        self.flow = flow
        self.token = secrets.token_urlsafe(24)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # never log the token/QR
                pass

            def _authorized(self) -> bool:
                qs = parse_qs(urlparse(self.path).query)
                return secrets.compare_digest(qs.get("token", [""])[0], outer.token)

            def do_GET(self):  # noqa: N802
                if not self._authorized():
                    self.send_response(403)
                    self.end_headers()
                    return
                path = urlparse(self.path).path
                if path == "/status.json":
                    body = json.dumps(outer.status()).encode()
                    ctype = "application/json"
                else:
                    body = _PAGE.encode()
                    ctype = "text/html; charset=utf-8"
                self.send_response(200)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        self._server = ThreadingHTTPServer(("127.0.0.1", port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    @property
    def url(self) -> str:
        port = self._server.server_address[1]
        return f"http://127.0.0.1:{port}/?token={self.token}"

    def status(self) -> dict:
        flow = self.flow
        out: dict = {
            "state": flow.state,
            "pin": flow.pin if flow.state == "waiting_for_pin" else None,
            "error": flow.error,
            "qr_expires_in_seconds": qr_expires_in(flow.qr_generated_at),
        }
        if flow.qr_png and flow.state == "waiting_for_scan":
            out["qr_png_b64"] = base64.b64encode(flow.qr_png).decode()
        return out

    def start(self) -> str:
        self._thread.start()
        return self.url

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()
