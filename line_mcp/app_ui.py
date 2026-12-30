"""MCP Apps (SEP-1865) dashboard: the LINE-style UI ships inside the server.

Hosts that support the ``io.modelcontextprotocol/ui`` extension render
``ui://line/dashboard`` in a sandboxed iframe inside the chat — on a phone
that means the LINE UI opens right in the AI app, with nothing for the user
to build or host. The page talks JSON-RPC over ``postMessage`` with the
host: ``ui/initialize`` handshake, ``ui/notifications/tool-result`` for the
initial data, and ``tools/call`` for everything after that. Hosts without
MCP Apps support simply show the tool's text/structured result as before.

Safety rules baked into the page:
- reads never mark anything read (no line_mark_read call anywhere);
- sending is preview -> explicit on-screen approval -> line_send, always;
- no external resources, no network access from the page itself.
"""

from __future__ import annotations

DASHBOARD_URI = "ui://line/dashboard"
DASHBOARD_MIME = "text/html;profile=mcp-app"
# Tool metadata linking line_dashboard to the UI resource (SEP-1865).
# The flat legacy key is written alongside for pre-GA hosts.
DASHBOARD_TOOL_META = {
    "ui": {"resourceUri": DASHBOARD_URI, "visibility": ["model", "app"]},
    "ui/resourceUri": DASHBOARD_URI,
}
DASHBOARD_RESOURCE_META = {
    "ui": {
        "csp": {"connectDomains": [], "resourceDomains": []},
        "prefersBorder": True,
    }
}

DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="ja">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1, viewport-fit=cover">
<title>LINE司令塔</title>
<style>
:root{--green:#06c755;--green-d:#05a648;--bg:#8ea6c1;--panel:#fff;--ink:#1c1e21;--muted:#6b7280;--line:#e5e7eb;--bubble-me:#a8e063;--danger:#d93025}
*{box-sizing:border-box;-webkit-tap-highlight-color:transparent}
html,body{margin:0;padding:0;font-family:-apple-system,"Hiragino Sans","Noto Sans JP",sans-serif;color:var(--ink);background:#f4f6f8;font-size:15px}
header{position:sticky;top:0;z-index:5;background:var(--green);color:#fff;padding:10px 14px;display:flex;align-items:center;gap:10px}
header .title{font-weight:700;font-size:17px;flex:1}
header button{background:rgba(255,255,255,.2);border:0;color:#fff;border-radius:999px;padding:6px 12px;font-size:13px;cursor:pointer}
main{max-width:640px;margin:0 auto;padding:12px 12px 32px}
.card{background:var(--panel);border-radius:14px;padding:14px;margin-bottom:12px;box-shadow:0 1px 3px rgba(0,0,0,.06)}
.card h2{margin:0 0 10px;font-size:14px;color:var(--muted);font-weight:700}
.big{font-size:26px;font-weight:800}
.big small{font-size:13px;color:var(--muted);font-weight:600}
.row{display:flex;align-items:center;gap:10px;padding:10px 4px;border-top:1px solid var(--line);cursor:pointer}
.row:first-of-type{border-top:0}
.avatar{width:42px;height:42px;border-radius:50%;background:var(--green);color:#fff;display:flex;align-items:center;justify-content:center;font-weight:700;flex:none}
.row .body{flex:1;min-width:0}
.row .name{font-weight:700;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.row .preview{color:var(--muted);font-size:13px;white-space:nowrap;overflow:hidden;text-overflow:ellipsis}
.row .when{color:var(--muted);font-size:11px;text-align:right;flex:none}
.badge{background:var(--green);color:#fff;border-radius:999px;min-width:20px;height:20px;padding:0 6px;font-size:11px;font-weight:700;display:inline-flex;align-items:center;justify-content:center}
.imp{padding:10px 4px;border-top:1px solid var(--line);cursor:pointer}
.imp:first-of-type{border-top:0}
.imp .meta{font-size:12px;color:var(--muted)}
.imp .text{margin:2px 0;word-break:break-word}
.imp .reasons{font-size:11px;color:var(--green-d)}
.empty{color:var(--muted);padding:8px 4px}
#chatview{display:none;flex-direction:column;height:calc(100dvh - 49px);max-width:640px;margin:0 auto}
#messages{flex:1;overflow-y:auto;background:var(--bg);padding:14px 12px}
.msg{margin:0 0 10px;display:flex;flex-direction:column}
.msg .who{font-size:11px;color:#fff;margin:0 0 2px 4px;text-shadow:0 1px 2px rgba(0,0,0,.25)}
.bubble{max-width:78%;padding:9px 12px;border-radius:16px;background:#fff;word-break:break-word;white-space:pre-wrap;line-height:1.45}
.msg.me{align-items:flex-end}
.msg.me .bubble{background:var(--bubble-me);border-bottom-right-radius:4px}
.msg:not(.me) .bubble{border-bottom-left-radius:4px}
.msg .when{font-size:10px;color:#fff;margin-top:2px;text-shadow:0 1px 2px rgba(0,0,0,.25)}
#composer{display:flex;gap:8px;padding:10px;background:#fff;border-top:1px solid var(--line)}
#composer textarea{flex:1;border:1px solid var(--line);border-radius:18px;padding:10px 14px;font-size:16px;resize:none;max-height:96px;font-family:inherit}
#composer button{background:var(--green);color:#fff;border:0;border-radius:999px;padding:0 18px;font-weight:700;cursor:pointer}
#composer button:disabled{background:#c9ced6}
#modal{display:none;position:fixed;inset:0;background:rgba(0,0,0,.45);z-index:10;align-items:flex-end;justify-content:center}
#modal .sheet{background:#fff;border-radius:18px 18px 0 0;padding:18px;width:100%;max-width:640px}
#modal .sheet h3{margin:0 0 8px}
#modal .dest{color:var(--muted);font-size:13px}
#modal .text{background:#f4f6f8;border-radius:12px;padding:12px;white-space:pre-wrap;word-break:break-word;margin:10px 0}
#modal .warn{color:var(--danger);font-size:13px}
#modal .actions{display:flex;gap:10px;margin-top:14px}
#modal button{flex:1;padding:13px;border-radius:999px;border:0;font-weight:700;font-size:15px;cursor:pointer}
#cancel{background:#eef1f4}
#approve{background:var(--green);color:#fff}
#status{padding:10px 14px;color:var(--muted);font-size:13px;text-align:center}
.hidden{display:none!important}
</style>
</head>
<body>
<header>
  <button id="back" class="hidden">‹ 戻る</button>
  <div class="title" id="title">LINE司令塔</div>
  <button id="refresh">更新</button>
</header>
<div id="status">読み込み中…</div>
<main id="home" class="hidden">
  <section class="card">
    <h2>未読</h2>
    <div class="big"><span id="unread-msgs">–</span> <small>件 / <span id="unread-chats">–</span> チャット</small></div>
    <div class="empty">読んでも既読は付きません</div>
  </section>
  <section class="card" id="important-card">
    <h2>大切そうなメッセージ</h2>
    <div id="important"></div>
  </section>
  <section class="card">
    <h2>チャット</h2>
    <div id="chats"></div>
  </section>
</main>
<section id="chatview">
  <div id="messages"></div>
  <div id="composer">
    <textarea id="draft" rows="1" placeholder="メッセージを入力"></textarea>
    <button id="preview-btn">確認</button>
  </div>
</section>
<div id="modal" role="dialog" aria-modal="true">
  <div class="sheet">
    <h3>この内容で送りますか？</h3>
    <div class="dest" id="modal-dest"></div>
    <div class="text" id="modal-text"></div>
    <div class="warn" id="modal-warn"></div>
    <div class="actions">
      <button id="cancel">やめる</button>
      <button id="approve">送信する</button>
    </div>
  </div>
</div>
<script>
"use strict";
// --- MCP Apps host bridge (JSON-RPC 2.0 over postMessage) ---
let nextId = 1;
const pending = new Map();
function post(msg){ window.parent.postMessage(Object.assign({jsonrpc:"2.0"}, msg), "*"); }
function request(method, params){
  const id = nextId++;
  return new Promise((resolve, reject) => {
    pending.set(id, {resolve, reject});
    post({id, method, params: params || {}});
    setTimeout(() => { if (pending.delete(id)) reject(new Error("timeout: " + method)); }, 60000);
  });
}
function notify(method, params){ post({method, params: params || {}}); }
window.addEventListener("message", (event) => {
  const msg = event.data;
  if (!msg || msg.jsonrpc !== "2.0") return;
  if (msg.id !== undefined && pending.has(msg.id)) {
    const {resolve, reject} = pending.get(msg.id);
    pending.delete(msg.id);
    if (msg.error) reject(new Error(msg.error.message || JSON.stringify(msg.error)));
    else resolve(msg.result);
    return;
  }
  if (msg.method === "ui/notifications/tool-result") renderDashboard(parseToolResult(msg.params));
  if (msg.method === "ui/notifications/tool-cancelled") setStatus("キャンセルされました");
});
function parseToolResult(result){
  if (!result || typeof result !== "object") return null;
  if (result.structuredContent) return result.structuredContent;
  const text = (result.content || []).filter(c => c.type === "text").map(c => c.text).join("\n");
  try { return JSON.parse(text); } catch { return {text}; }
}
async function callTool(name, args){
  const result = await request("tools/call", {name, arguments: args || {}});
  if (result && result.isError) {
    const text = (result.content || []).map(c => c.text || "").join("\n");
    throw new Error(text || (name + " failed"));
  }
  return parseToolResult(result);
}
// --- rendering ---
const $ = (id) => document.getElementById(id);
let currentChat = null;
function esc(s){ const d = document.createElement("div"); d.textContent = s == null ? "" : String(s); return d.innerHTML; }
function when(iso){
  if (!iso) return "";
  const d = new Date(iso), now = new Date();
  const hm = d.toLocaleTimeString("ja-JP", {hour:"2-digit", minute:"2-digit"});
  return d.toDateString() === now.toDateString() ? hm
    : (d.getMonth()+1) + "/" + d.getDate() + " " + hm;
}
function setStatus(text){ $("status").textContent = text || ""; $("status").classList.toggle("hidden", !text); }
function renderDashboard(data){
  if (!data || typeof data !== "object") return;
  const unread = data.unread || {};
  $("unread-msgs").textContent = unread.unread_messages ?? "–";
  $("unread-chats").textContent = unread.unread_chats ?? "–";
  const imp = (data.important && data.important.candidates) || [];
  $("important").innerHTML = imp.length ? imp.map(c =>
    `<div class="imp" data-chat="${esc(c.chat_id)}" data-name="${esc(c.chat_name||"")}">
       <div class="meta">${esc(c.chat_name||"")} ・ ${esc(c.sender||"")} ・ ${esc(when(c.time))}</div>
       <div class="text">${esc(c.preview||"")}</div>
       <div class="reasons">${esc((c.reasons||[]).join(" / "))}</div>
     </div>`).join("")
    : `<div class="empty">${esc(data.important_error || "大切そうな新着はありません")}</div>`;
  const chats = data.chats || [];
  $("chats").innerHTML = chats.length ? chats.map(c => {
    const last = c.last_message || {};
    return `<div class="row" data-chat="${esc(c.chat_id)}" data-name="${esc(c.name||"")}">
      <div class="avatar">${esc((c.name||"?").slice(0,1))}</div>
      <div class="body"><div class="name">${esc(c.name||c.chat_id)}</div>
      <div class="preview">${esc(last.text||"")}</div></div>
      <div class="when">${esc(when(last.time))}${c.unread ? `<br><span class="badge">${esc(c.unread)}</span>` : ""}</div>
    </div>`;
  }).join("") : `<div class="empty">チャットがありません</div>`;
  document.querySelectorAll("[data-chat]").forEach(el =>
    el.addEventListener("click", () => openChat(el.dataset.chat, el.dataset.name)));
  $("home").classList.remove("hidden");
  setStatus("");
}
async function refresh(){
  setStatus("更新中…");
  try { renderDashboard(await callTool("line_dashboard", {})); }
  catch (e) {
    try { // older server without line_dashboard: compose from the parts
      const [unread, important, chats] = await Promise.all([
        callTool("line_unread_summary", {}),
        callTool("line_important", {}).catch(() => ({candidates: []})),
        callTool("line_chats", {limit: 30})
      ]);
      renderDashboard({unread, important, chats});
    } catch (e2) { setStatus("読み込めませんでした: " + e2.message); }
  }
}
async function openChat(chatId, name){
  currentChat = {chat_id: chatId, name: name || chatId};
  $("title").textContent = currentChat.name;
  $("home").classList.add("hidden");
  $("back").classList.remove("hidden");
  $("chatview").style.display = "flex";
  $("messages").innerHTML = `<div class="empty" style="color:#fff">読み込み中…（既読は付きません）</div>`;
  try {
    const msgs = await callTool("line_read", {chat_id: chatId, count: 50});
    $("messages").innerHTML = (Array.isArray(msgs) ? msgs : []).map(m =>
      `<div class="msg ${m.from_me ? "me" : ""}">
         ${m.from_me ? "" : `<div class="who">${esc(m.sender_name||"")}</div>`}
         <div class="bubble">${esc(m.text || (m.has_image ? "[画像]" : "[メッセージ]"))}</div>
         <div class="when">${esc(when(m.time))}</div>
       </div>`).join("") || `<div class="empty" style="color:#fff">メッセージがありません</div>`;
    $("messages").scrollTop = $("messages").scrollHeight;
  } catch (e) {
    $("messages").innerHTML = `<div class="empty" style="color:#fff">読み込めませんでした: ${esc(e.message)}</div>`;
  }
}
function closeChat(){
  currentChat = null;
  $("title").textContent = "LINE司令塔";
  $("chatview").style.display = "none";
  $("back").classList.add("hidden");
  $("home").classList.remove("hidden");
}
// --- send: preview -> explicit approval -> line_send ---
let pendingSend = null;
async function previewSend(){
  const text = $("draft").value.trim();
  if (!currentChat || !text) return;
  $("preview-btn").disabled = true;
  try {
    const p = await callTool("line_preview_send", {chat_id: currentChat.chat_id, text});
    pendingSend = {chat_id: currentChat.chat_id, text};
    $("modal-dest").textContent = "宛先: " + (p.chat_name || currentChat.name) + "（" + (p.chars ?? text.length) + "文字）";
    $("modal-text").textContent = p.text || text;
    $("modal-warn").textContent = (p.warnings || []).join(" / ");
    $("modal").style.display = "flex";
  } catch (e) { setStatus("確認できませんでした: " + e.message); }
  finally { $("preview-btn").disabled = false; }
}
async function approveSend(){
  if (!pendingSend) return;
  const {chat_id, text} = pendingSend;
  pendingSend = null;
  $("modal").style.display = "none";
  try {
    await callTool("line_send", {chat_id, text});
    $("draft").value = "";
    await openChat(chat_id, currentChat && currentChat.name);
  } catch (e) { setStatus("送信できませんでした: " + e.message); }
}
$("back").addEventListener("click", closeChat);
$("refresh").addEventListener("click", () => currentChat ? openChat(currentChat.chat_id, currentChat.name) : refresh());
$("preview-btn").addEventListener("click", previewSend);
$("cancel").addEventListener("click", () => { pendingSend = null; $("modal").style.display = "none"; });
$("approve").addEventListener("click", approveSend);
// --- handshake, then initial data via tool-result or a direct call ---
(async () => {
  try {
    await request("ui/initialize", {
      protocolVersion: "2026-01-26",
      appInfo: {name: "line-dashboard", version: "1.0.0"},
      appCapabilities: {}
    });
    notify("ui/notifications/initialized", {});
    // If the host does not push a tool-result shortly, fetch it ourselves.
    setTimeout(() => { if ($("home").classList.contains("hidden")) refresh(); }, 2500);
  } catch (e) {
    setStatus("このホストではUI連携が使えません。チャットのテキスト結果を見てください。");
  }
})();
</script>
</body>
</html>
"""
