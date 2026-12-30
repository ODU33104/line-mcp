"""LINE-style local UI: token gate, confirm-before-send, loopback only."""

import json
import urllib.error
import urllib.request

import pytest

from line_mcp.ui import UiServer


class FakeBackend:
    def __init__(self):
        self.sent = []
        self.scheduled = []
        self.templates = [{"name": "挨拶", "text": "お疲れさまです",
                           "placeholders": []}]

    def chats(self, limit=50):
        return [{"chat_id": "c1", "name": "家族", "unread": 2,
                 "last_message": {"text": "明日集合", "time": "2026-12-30T09:00:00+09:00"}}]

    def messages(self, chat_id, count=50):
        return [{"id": "1", "from_me": False, "sender_name": "睦恵",
                 "text": "明日集合", "time": "2026-12-30T09:00:00+09:00"}]

    def unread_summary(self):
        return {"unread_chats": 1, "unread_messages": 2, "chats": []}

    def important(self):
        raise RuntimeError("the local store is disabled")

    def preview(self, chat_id, text):
        return {"chat_id": chat_id, "chat_name": "家族", "text": text,
                "chars": len(text), "warnings": [], "sent": False}

    def send(self, chat_id, text):
        self.sent.append((chat_id, text))
        return {"sent": True, "message_id": "9"}

    def schedule(self, chat_id, text, send_at="", delay_minutes=0):
        item = {"id": "s1", "chat_id": chat_id, "text": text,
                "send_at": send_at, "status": "pending"}
        self.scheduled.append(item)
        return item

    def scheduled_list(self):
        return list(self.scheduled)

    def scheduled_cancel(self, item_id):
        return {"cancelled": True, "id": item_id}

    def scheduled_run_due(self):
        return {"sent": [], "failed": None, "still_pending": 0}

    def template_list(self):
        return list(self.templates)

    def template_save(self, name, text):
        return {"saved": True, "name": name}

    def template_delete(self, name):
        return {"deleted": True, "name": name}

    def template_preview(self, chat_id, name, variables=None):
        return self.preview(chat_id, "お疲れさまです")

    def template_send(self, chat_id, name, variables=None):
        return self.send(chat_id, "お疲れさまです")


@pytest.fixture()
def ui():
    backend = FakeBackend()
    server = UiServer(backend)
    server.start()
    yield server, backend
    server.stop()


def _get(server, path, token=True):
    req = urllib.request.Request(
        f"http://127.0.0.1:{server._server.server_address[1]}{path}",
        headers={"X-Line-Ui-Token": server.token} if token else {})
    with urllib.request.urlopen(req, timeout=5) as r:
        return r.status, r.headers, r.read().decode()


def _post(server, path, body, token=True):
    req = urllib.request.Request(
        f"http://127.0.0.1:{server._server.server_address[1]}{path}",
        data=json.dumps(body).encode(), method="POST",
        headers={"Content-Type": "application/json",
                 **({"X-Line-Ui-Token": server.token} if token else {})})
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())


def test_binds_loopback_only(ui):
    server, _ = ui
    assert server._server.server_address[0] == "127.0.0.1"
    assert server.url.startswith("http://127.0.0.1:")


def test_token_required_everywhere(ui):
    server, backend = ui
    with pytest.raises(urllib.error.HTTPError) as e:
        _get(server, "/", token=False)
    assert e.value.code == 403
    code, _ = _post(server, "/api/send",
                    {"chat_id": "c1", "text": "hi", "confirm": True}, token=False)
    assert code == 403
    assert backend.sent == []


def test_page_is_line_style_and_responsive(ui):
    server, _ = ui
    code, headers, page = _get(server, "/")
    assert code == 200
    assert "default-src 'none'" in headers["Content-Security-Policy"]
    assert "未読・重要" in page and "送信予約" in page and "テンプレート" in page
    assert "@media (max-width:720px)" in page  # smartphone layout
    assert "http://" not in page.split("<script>")[0].replace(
        "http://127.0.0.1", "")  # no external resources


def test_chats_messages_and_summary(ui):
    server, _ = ui
    _, _, body = _get(server, "/api/chats")
    assert json.loads(body)["chats"][0]["unread"] == 2
    _, _, body = _get(server, "/api/messages?chat_id=c1")
    assert json.loads(body)["messages"][0]["text"] == "明日集合"
    _, _, body = _get(server, "/api/summary")
    summary = json.loads(body)
    assert summary["unread"]["unread_messages"] == 2
    # important failing (store off) is reported, not fatal
    assert "disabled" in summary["important_error"]


def test_send_requires_explicit_confirm(ui):
    server, backend = ui
    code, data = _post(server, "/api/preview", {"chat_id": "c1", "text": "やあ"})
    assert code == 200 and data["result"]["sent"] is False
    code, data = _post(server, "/api/send", {"chat_id": "c1", "text": "やあ"})
    assert code == 400 and "承認" in data["error"]
    assert backend.sent == []
    code, data = _post(server, "/api/send",
                       {"chat_id": "c1", "text": "やあ", "confirm": True})
    assert code == 200 and backend.sent == [("c1", "やあ")]


def test_schedule_and_templates(ui):
    server, backend = ui
    code, _ = _post(server, "/api/schedule",
                    {"chat_id": "c1", "text": "後で", "send_at": "2026-12-31T00:00:00Z"})
    assert code == 400  # no confirm yet
    code, data = _post(server, "/api/schedule",
                       {"chat_id": "c1", "text": "後で",
                        "send_at": "2026-12-31T00:00:00Z", "confirm": True})
    assert code == 200 and data["result"]["status"] == "pending"
    _, _, body = _get(server, "/api/scheduled")
    assert json.loads(body)["items"][0]["id"] == "s1"
    code, _ = _post(server, "/api/scheduled/cancel", {"item_id": "s1"})
    assert code == 200
    code, _ = _post(server, "/api/scheduled/run-due", {})
    assert code == 400
    _, _, body = _get(server, "/api/templates")
    assert json.loads(body)["templates"][0]["name"] == "挨拶"
    code, _ = _post(server, "/api/template/send",
                    {"chat_id": "c1", "name": "挨拶", "variables": {}})
    assert code == 400
    code, _ = _post(server, "/api/template/send",
                    {"chat_id": "c1", "name": "挨拶", "variables": {},
                     "confirm": True})
    assert code == 200 and backend.sent[-1] == ("c1", "お疲れさまです")


def test_lan_opt_in_binds_all_interfaces_but_token_still_required():
    backend = FakeBackend()
    server = UiServer(backend, lan=True)
    server.start()
    try:
        assert server._server.server_address[0] == "0.0.0.0"
        # token gate is unchanged on the LAN binding
        with pytest.raises(urllib.error.HTTPError) as e:
            _get(server, "/", token=False)
        assert e.value.code == 403
        code, _ = _post(server, "/api/send",
                        {"chat_id": "c1", "text": "hi", "confirm": True},
                        token=False)
        assert code == 403
        assert backend.sent == []
        # send still needs explicit confirm even with the token
        code, _ = _post(server, "/api/send", {"chat_id": "c1", "text": "hi"})
        assert code == 400
        assert backend.sent == []
    finally:
        server.stop()


def test_lan_url_only_when_lan_enabled(monkeypatch):
    import line_mcp.ui as ui_mod

    monkeypatch.setattr(ui_mod, "lan_ip", lambda: "192.168.1.23")
    local = UiServer(FakeBackend())
    try:
        assert local.lan_url is None
        assert local.url.startswith("http://127.0.0.1:")
    finally:
        local._server.server_close()
    lan = UiServer(FakeBackend(), lan=True)
    try:
        port = lan._server.server_address[1]
        assert lan.lan_url == f"http://192.168.1.23:{port}/?token={lan.token}"
    finally:
        lan._server.server_close()


def test_page_bubbles_never_overflow_on_phone():
    from line_mcp.ui import _PAGE

    assert "overflow-x:hidden" in _PAGE
    assert "max-width:min(78%,calc(100vw - 48px))" in _PAGE
    assert "max-width:min(88%,calc(100vw - 40px))" in _PAGE
    assert "overflow-wrap:anywhere" in _PAGE
    assert "word-break:break-word" in _PAGE
