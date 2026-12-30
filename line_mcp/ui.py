"""A LINE-style local web UI for line-mcp.

Served on 127.0.0.1 only, behind a one-time token in the URL (the page
then sends it as a header on every API call). Nothing is exposed to the
network and nothing leaves the machine: the UI talks to the same guarded
code paths as the MCP tools (rate limit + abuse cooldown on sends), reads
never mark anything read, and every send goes preview -> explicit
confirmation in the page -> ``confirm: true`` on the API call.

Run it with ``line-mcp ui`` and open the printed URL in a browser on the
same machine. By default it binds to loopback only, so a phone cannot
open it directly. ``line-mcp ui --lan`` explicitly opts in to binding all
interfaces so a phone on the same Wi-Fi can open it (token still
required; see the warning printed at startup and docs/muse-setup.md).
"""

from __future__ import annotations

import json
import secrets
import socket
import threading
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

MAX_BODY = 64 * 1024


class UiBackend:
    """Default backend: the MCP tools' sync implementations.

    Imported lazily so importing this module (e.g. in tests with a fake
    backend) never pulls in the MCP server or touches the LINE session.
    """

    def _server(self):
        from . import server

        return server

    def chats(self, limit: int = 50) -> list:
        return self._server().line_chats.sync(limit=limit)

    def messages(self, chat_id: str, count: int = 50) -> list:
        return self._server().line_read.sync(chat_id=chat_id, count=count)

    def unread_summary(self) -> dict:
        return self._server().line_unread_summary.sync()

    def important(self) -> dict:
        return self._server().line_important.sync()

    def preview(self, chat_id: str, text: str) -> dict:
        return self._server().line_preview_send.sync(chat_id=chat_id, text=text)

    def send(self, chat_id: str, text: str) -> dict:
        server = self._server()
        server._send_guard()  # same rate limit / abuse cooldown as line_send
        return server.line_send.sync(chat_id=chat_id, text=text)

    def schedule(self, chat_id: str, text: str, send_at: str = "",
                 delay_minutes: int = 0) -> dict:
        return self._server().line_schedule_send.sync(
            chat_id=chat_id, text=text, send_at=send_at,
            delay_minutes=delay_minutes)

    def scheduled_list(self) -> list:
        return self._server().line_scheduled_list.sync()

    def scheduled_cancel(self, item_id: str) -> dict:
        return self._server().line_scheduled_cancel.sync(item_id=item_id)

    def scheduled_run_due(self) -> dict:
        return self._server().line_scheduled_run_due.sync()

    def template_list(self) -> list:
        return self._server().line_template_list.sync()

    def template_save(self, name: str, text: str) -> dict:
        return self._server().line_template_save.sync(name=name, text=text)

    def template_delete(self, name: str) -> dict:
        return self._server().line_template_delete.sync(name=name)

    def template_preview(self, chat_id: str, name: str,
                         variables: dict | None = None) -> dict:
        from . import outbox

        text = outbox.template_render(str(name or "").strip(), variables or {})
        return self.preview(chat_id, text)

    def template_send(self, chat_id: str, name: str,
                      variables: dict | None = None) -> dict:
        server = self._server()
        server._send_guard()
        return server.line_send_template.sync(
            chat_id=chat_id, name=name, variables=variables or {})


def _require_confirm(body: dict) -> None:
    if body.get("confirm") is not True:
        raise ValueError(
            "送信には画面での明示的な承認が必要です（confirm: true）。"
            "プレビューを確認してから承認してください。")


def lan_ip() -> str | None:
    """Best-effort LAN IPv4 of this machine (no traffic is sent)."""
    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    try:
        sock.connect(("192.168.0.1", 80))  # route lookup only
        ip = sock.getsockname()[0]
        return ip if ip and not ip.startswith("127.") else None
    except OSError:
        return None
    finally:
        sock.close()


def print_qr(url: str) -> bool:
    """Draw ``url`` as a terminal QR code; False if qrcode is unavailable."""
    try:
        import qrcode
    except ImportError:
        return False
    qr = qrcode.QRCode(border=1)
    qr.add_data(url)
    qr.make(fit=True)
    qr.print_ascii(invert=True)
    return True


class UiServer:
    """Threading HTTP server for the UI; token always required.

    Loopback only by default. ``lan=True`` binds all interfaces so a
    phone on the same Wi-Fi can open it — an explicit opt-in, because
    anyone on that network who learns the token URL can read and
    (with the in-page approval) send as you. Stop it when done.
    """

    def __init__(self, backend=None, *, port: int = 0, lan: bool = False) -> None:
        self.lan = lan
        self.backend = backend or UiBackend()
        self.token = secrets.token_urlsafe(24)
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # never log the token/messages
                pass

            # -- helpers -------------------------------------------------
            def _authorized(self) -> bool:
                header = self.headers.get("X-Line-Ui-Token", "")
                qs = parse_qs(urlparse(self.path).query)
                supplied = header or qs.get("token", [""])[0]
                return secrets.compare_digest(supplied, outer.token)

            def _same_origin(self) -> bool:
                origin = self.headers.get("Origin")
                if not origin:
                    return True
                host = self.headers.get("Host", "")
                return origin in (f"http://{host}", f"https://{host}")

            def _send(self, code: int, body: bytes, ctype: str) -> None:
                self.send_response(code)
                self.send_header("Content-Type", ctype)
                self.send_header("Cache-Control", "no-store")
                self.send_header("X-Content-Type-Options", "nosniff")
                self.send_header(
                    "Content-Security-Policy",
                    "default-src 'none'; style-src 'unsafe-inline'; "
                    "script-src 'unsafe-inline'; connect-src 'self'; "
                    "img-src data:; base-uri 'none'; form-action 'none'")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def _json(self, code: int, payload) -> None:
                self._send(code, json.dumps(payload, ensure_ascii=False).encode(),
                           "application/json; charset=utf-8")

            def _body(self) -> dict:
                length = int(self.headers.get("Content-Length") or 0)
                if length > MAX_BODY:
                    raise ValueError("request body too large")
                raw = self.rfile.read(length) if length else b"{}"
                data = json.loads(raw.decode("utf-8") or "{}")
                if not isinstance(data, dict):
                    raise ValueError("JSON object expected")
                return data

            # -- routing -------------------------------------------------
            def do_GET(self):  # noqa: N802
                if not self._authorized():
                    self._json(403, {"error": "invalid or missing token"})
                    return
                parsed = urlparse(self.path)
                qs = parse_qs(parsed.query)
                try:
                    if parsed.path == "/":
                        self._send(200, _PAGE.encode(), "text/html; charset=utf-8")
                    elif parsed.path == "/api/chats":
                        self._json(200, {"chats": outer.backend.chats()})
                    elif parsed.path == "/api/messages":
                        chat_id = qs.get("chat_id", [""])[0]
                        count = int(qs.get("count", ["50"])[0])
                        self._json(200, {"messages": outer.backend.messages(
                            chat_id, max(1, min(200, count)))})
                    elif parsed.path == "/api/summary":
                        self._json(200, outer._summary())
                    elif parsed.path == "/api/scheduled":
                        self._json(200, {"items": outer.backend.scheduled_list()})
                    elif parsed.path == "/api/templates":
                        self._json(200, {"templates": outer.backend.template_list()})
                    else:
                        self._json(404, {"error": "not found"})
                except Exception as exc:  # surface, never crash the UI
                    self._json(400, {"error": str(exc)})

            def do_POST(self):  # noqa: N802
                if not self._authorized() or not self._same_origin():
                    self._json(403, {"error": "invalid or missing token"})
                    return
                path = urlparse(self.path).path
                try:
                    body = self._body()
                    b = outer.backend
                    if path == "/api/preview":
                        result = b.preview(body.get("chat_id", ""), body.get("text", ""))
                    elif path == "/api/send":
                        _require_confirm(body)
                        result = b.send(body.get("chat_id", ""), body.get("text", ""))
                    elif path == "/api/schedule":
                        _require_confirm(body)
                        result = b.schedule(
                            body.get("chat_id", ""), body.get("text", ""),
                            send_at=body.get("send_at", "") or "",
                            delay_minutes=int(body.get("delay_minutes") or 0))
                    elif path == "/api/scheduled/cancel":
                        result = b.scheduled_cancel(body.get("item_id", ""))
                    elif path == "/api/scheduled/run-due":
                        _require_confirm(body)
                        result = b.scheduled_run_due()
                    elif path == "/api/template/save":
                        result = b.template_save(body.get("name", ""), body.get("text", ""))
                    elif path == "/api/template/delete":
                        result = b.template_delete(body.get("name", ""))
                    elif path == "/api/template/preview":
                        result = b.template_preview(
                            body.get("chat_id", ""), body.get("name", ""),
                            body.get("variables") or {})
                    elif path == "/api/template/send":
                        _require_confirm(body)
                        result = b.template_send(
                            body.get("chat_id", ""), body.get("name", ""),
                            body.get("variables") or {})
                    else:
                        self._json(404, {"error": "not found"})
                        return
                    self._json(200, {"result": result})
                except Exception as exc:
                    self._json(400, {"error": str(exc)})

        self._server = ThreadingHTTPServer(
            ("0.0.0.0" if lan else "127.0.0.1", port), Handler)
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)

    def _summary(self) -> dict:
        out: dict = {}
        try:
            out["unread"] = self.backend.unread_summary()
        except Exception as exc:
            out["unread_error"] = str(exc)
        try:
            out["important"] = self.backend.important()
        except Exception as exc:  # e.g. local store disabled
            out["important_error"] = str(exc)
        return out

    @property
    def url(self) -> str:
        port = self._server.server_address[1]
        return f"http://127.0.0.1:{port}/?token={self.token}"

    @property
    def lan_url(self) -> str | None:
        """URL for a phone on the same Wi-Fi (only meaningful with lan)."""
        if not self.lan:
            return None
        ip = lan_ip()
        if not ip:
            return None
        port = self._server.server_address[1]
        return f"http://{ip}:{port}/?token={self.token}"

    def start(self) -> str:
        self._thread.start()
        return self.url

    def serve_forever(self) -> None:
        self._server.serve_forever()

    def stop(self) -> None:
        self._server.shutdown()
        self._server.server_close()

    def close(self) -> None:
        """Close without shutdown() (after serve_forever already exited)."""
        self._server.server_close()


_PAGE = r"""<!doctype html>
<html lang="ja"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>LINE — line-mcp UI</title>
<style>
 *{box-sizing:border-box} html,body{max-width:100%;overflow-x:hidden} body{margin:0;font-family:system-ui,-apple-system,sans-serif;
  background:#8cabd9;color:#1c2733;height:100dvh;display:flex;flex-direction:column}
 header{background:#06c755;color:#fff;padding:10px 14px;display:flex;gap:10px;
  align-items:center;flex-wrap:wrap}
 header b{font-size:18px} header .muted{opacity:.85;font-size:12px}
 header nav{margin-left:auto;display:flex;gap:6px;flex-wrap:wrap}
 button{border:0;border-radius:999px;padding:8px 14px;background:#fff;color:#06a648;
  font-weight:600;cursor:pointer;font-size:14px}
 button.primary{background:#06c755;color:#fff} button.ghost{background:rgba(255,255,255,.25);color:#fff}
 button:disabled{opacity:.5;cursor:default}
 main{flex:1;display:flex;min-height:0;min-width:0}
 #chats{width:320px;max-width:42vw;min-width:0;background:#fff;overflow-y:auto;overflow-x:hidden;border-right:1px solid #d7e0ea}
 .chat{padding:12px 14px;border-bottom:1px solid #eef2f6;cursor:pointer;display:flex;gap:10px}
 .chat:hover,.chat.active{background:#f0faf3}
 .avatar{width:44px;height:44px;border-radius:50%;background:#06c755;color:#fff;flex:none;
  display:flex;align-items:center;justify-content:center;font-weight:700}
 .chat .meta{flex:1;min-width:0} .chat .name{font-weight:600;white-space:nowrap;
  overflow:hidden;text-overflow:ellipsis}
 .chat .preview{color:#66788a;font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
 .badge{background:#06c755;color:#fff;border-radius:999px;min-width:22px;height:22px;
  padding:0 6px;display:flex;align-items:center;justify-content:center;font-size:12px;font-weight:700}
 #pane{flex:1;display:flex;flex-direction:column;min-width:0}
 #title{background:rgba(255,255,255,.92);padding:10px 14px;font-weight:700;
  display:flex;gap:8px;align-items:center}
 #messages{flex:1;overflow-y:auto;overflow-x:hidden;padding:16px 12px;display:flex;flex-direction:column;gap:8px}
 .row{display:flex;flex-direction:column;max-width:min(78%,calc(100vw - 48px));min-width:0}
 .row.me{align-self:flex-end;align-items:flex-end} .row.them{align-self:flex-start}
 .sender{font-size:11px;color:#33475c;margin:0 4px 2px}
 .bubble{max-width:100%;min-width:0;padding:10px 13px;border-radius:18px;background:#fff;
  white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word;line-height:1.55;
  font-size:15.5px;box-shadow:0 1px 2px rgba(0,0,0,.08)}
 .me .bubble{background:#8de969;border-top-right-radius:4px}
 .them .bubble{border-top-left-radius:4px}
 .time{font-size:10px;color:#33475c;margin:2px 4px}
 #composer{background:#fff;padding:10px;display:flex;gap:8px;align-items:flex-end}
 #text{flex:1;min-width:0;border:1px solid #cfd9e3;border-radius:20px;padding:10px 14px;font-size:16px;
  resize:none;max-height:120px;font-family:inherit}
 #panel{display:none;flex:1;min-width:0;overflow-y:auto;overflow-x:hidden;background:#f6f9fb;padding:16px}
 .card{background:#fff;border-radius:14px;padding:14px;margin:0 0 12px;box-shadow:0 1px 4px rgba(0,0,0,.06)}
 .card h3{margin:0 0 8px} .small{font-size:13px;color:#5a6b7a}
 .item{padding:8px 0;border-bottom:1px solid #eef2f6;overflow-wrap:anywhere;word-break:break-word;line-height:1.5} .item:last-child{border-bottom:0}
 input[type=text],input[type=datetime-local]{border:1px solid #cfd9e3;border-radius:10px;
  padding:9px 11px;font-size:16px;width:100%;margin:4px 0 8px;font-family:inherit}
 #modal{display:none;position:fixed;inset:0;background:rgba(0,0,0,.45);
  align-items:center;justify-content:center;padding:16px;z-index:10}
 #modal .box{background:#fff;border-radius:16px;padding:18px;max-width:520px;width:100%;max-height:92dvh;overflow-y:auto;overflow-x:hidden;overflow-wrap:anywhere;word-break:break-word}
 #modal .actions{display:flex;gap:8px;justify-content:flex-end;margin-top:14px;flex-wrap:wrap}
 #toast{position:fixed;left:50%;bottom:22px;transform:translateX(-50%);background:#1c2733;
  color:#fff;padding:10px 16px;border-radius:999px;display:none;max-width:92vw;z-index:20;overflow-wrap:anywhere;text-align:center}
 .warn{color:#b3261e;font-size:13px}
 @media (max-width:720px){
  #chats{width:100%;max-width:none} #pane{display:none;width:100%}
  body.open #chats{display:none} body.open #pane{display:flex}
  #back{display:inline-block!important} .row{max-width:min(88%,calc(100vw - 40px))}
 }
 #back{display:none;background:#e8f6ee}
</style></head><body>
<header><b>LINE</b><span class="muted">line-mcp ローカルUI（既読は付きません）</span>
<nav>
 <button class="ghost" onclick="showPanel('summary')">未読・重要</button>
 <button class="ghost" onclick="showPanel('scheduled')">送信予約</button>
 <button class="ghost" onclick="showPanel('templates')">テンプレート</button>
 <button class="ghost" onclick="refreshAll()">更新</button>
</nav></header>
<main>
 <section id="chats" aria-label="チャット一覧"></section>
 <section id="pane">
  <div id="title"><button id="back" onclick="document.body.classList.remove('open')">← 一覧</button>
   <span id="chatName">チャットを選んでください</span></div>
  <div id="messages"></div>
  <div id="composer">
   <textarea id="text" rows="1" placeholder="メッセージを入力（送信前にプレビュー確認）"></textarea>
   <button onclick="askSchedule()">予約</button>
   <button class="primary" onclick="askSend()">送信</button>
  </div>
 </section>
 <section id="panel"></section>
</main>
<div id="modal"><div class="box"><h3 id="modalTitle"></h3><div id="modalBody"></div>
 <div class="actions"><button onclick="closeModal()">キャンセル</button>
 <button class="primary" id="modalOk">承認して実行</button></div></div></div>
<div id="toast"></div>
<script>
const token = new URLSearchParams(location.search).get("token");
let current = null, chats = [];
const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c =>
  ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
function toast(msg){ const t=$("toast"); t.textContent=msg; t.style.display="block";
  setTimeout(()=>t.style.display="none", 3600); }
async function api(path, body){
  const r = await fetch(path, body === undefined ? {headers:{"X-Line-Ui-Token":token}} :
    {method:"POST", headers:{"X-Line-Ui-Token":token,"Content-Type":"application/json"},
     body:JSON.stringify(body)});
  const data = await r.json().catch(()=>({}));
  if(!r.ok) throw new Error(data.error || ("HTTP " + r.status));
  return data;
}
function fmtTime(t){ if(!t) return ""; const d=new Date(t);
  return isNaN(d) ? String(t) : d.toLocaleString("ja-JP",{month:"numeric",day:"numeric",
   hour:"2-digit",minute:"2-digit"}); }
async function loadChats(){
  const data = await api("/api/chats"); chats = data.chats || [];
  $("chats").innerHTML = chats.map(c => {
    const last = c.last_message || {};
    return `<div class="chat ${current===c.chat_id?"active":""}" onclick="openChat('${esc(c.chat_id)}')">
     <div class="avatar">${esc((c.name||"?").slice(0,1))}</div>
     <div class="meta"><div class="name">${esc(c.name||c.chat_id)}</div>
     <div class="preview">${esc(last.text||"")}</div>
     <div class="small">${esc(fmtTime(last.time))}</div></div>
     ${c.unread?`<div class="badge">${esc(c.unread)}</div>`:""}</div>`;
  }).join("") || '<div class="chat">チャットがありません</div>';
}
async function openChat(chatId){
  current = chatId; $("panel").style.display="none"; $("pane").style.display="flex";
  document.body.classList.add("open");
  const chat = chats.find(c=>c.chat_id===chatId);
  $("chatName").textContent = chat ? (chat.name||chatId) : chatId;
  await loadChats();
  const data = await api("/api/messages?chat_id="+encodeURIComponent(chatId)+"&count=50");
  $("messages").innerHTML = (data.messages||[]).map(m => `
   <div class="row ${m.from_me?"me":"them"}">
    ${m.from_me?"":`<div class="sender">${esc(m.sender_name||"")}</div>`}
    <div class="bubble">${esc(m.text||"")}</div>
    <div class="time">${esc(fmtTime(m.time))}</div></div>`).join("");
  $("messages").scrollTop = $("messages").scrollHeight;
}
function confirmModal(title, html, onOk){
  $("modalTitle").textContent = title; $("modalBody").innerHTML = html;
  $("modal").style.display = "flex";
  $("modalOk").onclick = async () => { closeModal();
    try{ await onOk(); }catch(e){ toast("失敗: " + e.message); } };
}
function closeModal(){ $("modal").style.display = "none"; }
function previewHtml(p){
  return `<p>宛先: <b>${esc(p.chat_name||p.chat_id)}</b></p>
   <div class="bubble" style="background:#8de969">${esc(p.text)}</div>
   <p class="small">${esc(p.chars)}文字</p>
   ${(p.warnings||[]).map(w=>`<p class="warn">⚠ ${esc(w)}</p>`).join("")}`;
}
async function askSend(){
  if(!current) return toast("先にチャットを選んでください");
  const text = $("text").value;
  try{
    const {result} = await api("/api/preview", {chat_id:current, text});
    confirmModal("この内容で送信しますか？", previewHtml(result), async () => {
      await api("/api/send", {chat_id:current, text, confirm:true});
      $("text").value = ""; toast("送信しました"); await openChat(current);
    });
  }catch(e){ toast("失敗: " + e.message); }
}
async function askSchedule(){
  if(!current) return toast("先にチャットを選んでください");
  const text = $("text").value;
  try{
    const {result} = await api("/api/preview", {chat_id:current, text});
    confirmModal("送信予約", previewHtml(result) +
      `<label class="small">送信日時</label>
       <input type="datetime-local" id="sendAt">`, async () => {
      const v = $("sendAt").value;
      if(!v) throw new Error("送信日時を選んでください");
      await api("/api/schedule", {chat_id:current, text,
        send_at:new Date(v).toISOString(), confirm:true});
      $("text").value = ""; toast("送信予約しました（UI/サーバー起動中に送信）");
    });
  }catch(e){ toast("失敗: " + e.message); }
}
async function showPanel(kind){
  document.body.classList.remove("open");
  $("pane").style.display = "none"; $("panel").style.display = "block";
  try{
    if(kind === "summary"){
      const s = await api("/api/summary");
      const u = s.unread || {}, imp = s.important || {};
      $("panel").innerHTML = `
       <div class="card"><h3>未読要約</h3>
        ${s.unread_error?`<p class="warn">${esc(s.unread_error)}</p>`:
         `<p>未読 ${esc(u.unread_messages||0)}件 / ${esc(u.unread_chats||0)}チャット</p>` +
          (u.chats||[]).map(c=>`<div class="item"><b>${esc(c.chat_name)}</b>
           <span class="badge" style="display:inline-flex">${esc(c.unread)}</span>
           <div class="small">${esc(c.last_sender||"")} ${esc(fmtTime(c.last_time))}</div>
           <div>${esc(c.last_preview||"")}</div></div>`).join("")}
       </div>
       <div class="card"><h3>重要候補（根拠付き・候補です）</h3>
        ${s.important_error?`<p class="warn">${esc(s.important_error)}</p>`:
          (imp.candidates||[]).map(c=>`<div class="item"><b>${esc(c.chat_name)}</b>
           <span class="small">${esc(c.sender||"")} ${esc(fmtTime(c.time))} score ${esc(c.score)}</span>
           <div>${esc(c.preview||"")}</div>
           <div class="small">${esc((c.reasons||[]).join(" / "))}</div></div>`).join("")
           || '<p class="small">候補はありません</p>'}
       </div>`;
    } else if(kind === "scheduled"){
      const {items} = await api("/api/scheduled");
      $("panel").innerHTML = `<div class="card"><h3>送信予約</h3>
       <p class="small">UIまたはMCPサーバーが動いている間に送信されます。</p>
       <button class="primary" onclick="runDue()">期限分を今すぐ送信</button>
       ${(items||[]).map(i=>`<div class="item"><b>${esc(i.chat_name||i.chat_id)}</b>
         <span class="small">${esc(i.status)} / ${esc(fmtTime(i.send_at))}</span>
         <div>${esc(i.text)}</div>
         ${i.status==="pending"?`<button onclick="cancelScheduled('${esc(i.id)}')">取消</button>`:""}
         ${i.error?`<div class="warn">${esc(i.error)}</div>`:""}</div>`).join("")
         || '<p class="small">予約はありません</p>'}</div>`;
    } else {
      const {templates} = await api("/api/templates");
      $("panel").innerHTML = `<div class="card"><h3>テンプレート</h3>
       ${(templates||[]).map(t=>`<div class="item"><b>${esc(t.name)}</b>
         <div>${esc(t.text)}</div>
         <div class="small">変数: ${esc((t.placeholders||[]).join(", ")||"なし")}</div>
         <button onclick="useTemplate('${esc(t.name)}')">このチャットで使う</button>
         <button onclick="deleteTemplate('${esc(t.name)}')">削除</button></div>`).join("")
         || '<p class="small">テンプレートはありません</p>'}
       <h3 style="margin-top:16px">新規保存</h3>
       <input type="text" id="tplName" placeholder="名前">
       <input type="text" id="tplText" placeholder="本文（{date} のような変数OK）">
       <button class="primary" onclick="saveTemplate()">保存</button></div>`;
    }
  }catch(e){ toast("失敗: " + e.message); }
}
async function runDue(){
  confirmModal("期限分の送信", "<p>期限が来た予約を今すぐ送信しますか？</p>", async () => {
    const {result} = await api("/api/scheduled/run-due", {confirm:true});
    toast("送信 " + ((result.sent||[]).length) + "件"); showPanel("scheduled");
  });
}
async function cancelScheduled(id){
  try{ await api("/api/scheduled/cancel", {item_id:id}); toast("取消しました");
    showPanel("scheduled"); }catch(e){ toast("失敗: " + e.message); }
}
async function saveTemplate(){
  try{ await api("/api/template/save",
    {name:$("tplName").value, text:$("tplText").value});
    toast("保存しました"); showPanel("templates"); }
  catch(e){ toast("失敗: " + e.message); }
}
async function deleteTemplate(name){
  try{ await api("/api/template/delete", {name}); toast("削除しました");
    showPanel("templates"); }catch(e){ toast("失敗: " + e.message); }
}
async function useTemplate(name){
  if(!current) return toast("先にチャットを選んでください");
  try{
    const {result} = await api("/api/template/preview",
      {chat_id:current, name, variables:{}});
    confirmModal("テンプレート送信", previewHtml(result), async () => {
      await api("/api/template/send", {chat_id:current, name, variables:{}, confirm:true});
      toast("送信しました"); await openChat(current);
    });
  }catch(e){ toast("失敗: " + e.message + "（変数が必要な場合はAI経由でどうぞ）"); }
}
async function refreshAll(){ try{ await loadChats(); toast("更新しました"); }
  catch(e){ toast("失敗: " + e.message); } }
loadChats().catch(e => toast("読み込み失敗: " + e.message));
</script></body></html>
"""
