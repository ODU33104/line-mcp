"""Muse connector registration + login page (offline, no LINE account)."""

from __future__ import annotations

import json
import os
import urllib.request

import pytest

from line_mcp import muse_connector as MC
from line_mcp.login_page import LoginPageServer, qr_expires_in

REPO = os.path.join(os.path.dirname(__file__), "..")


def test_setup_muse_writes_and_is_idempotent(tmp_path):
    target = tmp_path / "custom.line"
    lines = MC.setup_muse_connector(str(target))
    assert (target / "connector.yaml").read_text() == MC.CONNECTOR_YAML
    assert (target / "CONNECTOR.md").read_text() == MC.CONNECTOR_MD
    assert all("written" in line for line in lines)
    lines = MC.setup_muse_connector(str(target))
    assert all("already up to date" in line for line in lines)


def test_setup_muse_refuses_to_clobber_without_force(tmp_path):
    target = tmp_path / "custom.line"
    target.mkdir()
    (target / "CONNECTOR.md").write_text("my own notes\n")
    with pytest.raises(RuntimeError, match="--force"):
        MC.setup_muse_connector(str(target))
    # nothing half-written
    assert not (target / "connector.yaml").exists()
    assert (target / "CONNECTOR.md").read_text() == "my own notes\n"
    MC.setup_muse_connector(str(target), force=True)
    assert (target / "CONNECTOR.md").read_text() == MC.CONNECTOR_MD


def test_templates_mirror_embedded_text():
    for name, content in MC.FILES.items():
        path = os.path.join(REPO, "templates", "muse", name)
        assert open(path, encoding="utf-8").read() == content


class FakeFlow:
    state = "waiting_for_scan"
    qr_png = b"\x89PNG-fake"
    qr_generated_at = None
    pin = None
    error = None


def test_login_page_serves_qr_status_and_requires_token():
    flow = FakeFlow()
    import time

    flow.qr_generated_at = time.time()
    page = LoginPageServer(flow)
    url = page.start()
    try:
        html = urllib.request.urlopen(url, timeout=5).read().decode()
        assert "QRスキャナー" in html and "count" in html
        status_url = url.replace("/?", "/status.json?")
        status = json.loads(urllib.request.urlopen(status_url, timeout=5).read())
        assert status["state"] == "waiting_for_scan"
        assert status["qr_png_b64"]
        assert 0 < status["qr_expires_in_seconds"] <= 180
        with pytest.raises(urllib.error.HTTPError):
            urllib.request.urlopen(url.split("?")[0], timeout=5)
        flow.state, flow.pin = "waiting_for_pin", "123456"
        status = json.loads(urllib.request.urlopen(status_url, timeout=5).read())
        assert status["pin"] == "123456" and "qr_png_b64" not in status
    finally:
        page.stop()


def test_qr_expires_in_counts_down():
    assert qr_expires_in(1000.0, now=1000.0) == 180
    assert qr_expires_in(1000.0, now=1100.0) == 80
    assert qr_expires_in(1000.0, now=9999.0) == 0
    assert qr_expires_in(None) == 180
