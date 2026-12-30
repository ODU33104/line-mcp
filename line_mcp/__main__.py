"""line-mcp: `line-mcp login` (QR), `line-mcp serve` (MCP over stdio), `line-mcp doctor`."""

from __future__ import annotations

import argparse
import os
import subprocess
import sys


LOGIN_GUIDANCE = """\
LINE login — read this before the QR appears:
  1. Show the QR on a SEPARATE screen (this computer / another display).
     LINE blocks QR image import, and your phone cannot scan its own screen.
  2. On your phone, open LINE -> Home -> QR scanner and scan directly.
  3. Each QR lasts about 2-3 minutes; a fresh one appears automatically
     (for up to 10 minutes), so do not rush or screenshot it.
  4. After scanning, LINE may ask for a PIN — it is shown here / on the page.
  5. Success = "Logged in as ..." below, then run `line-mcp doctor`.
The QR is a login secret: it is deleted when login ends; never share it.
"""


def cmd_login(args) -> int:
    from okline.qrterm import print_qr

    from .client import session_path
    from .login import LoginFlow

    print(LOGIN_GUIDANCE, flush=True)

    qr_path = os.path.join(os.path.dirname(session_path()), "qr.png")
    flow: LoginFlow

    def on_qr(url: str) -> None:
        os.makedirs(os.path.dirname(qr_path), mode=0o700, exist_ok=True)
        with open(qr_path, "wb") as f:
            f.write(flow.qr_png or b"")
        print("\nScan this QR with LINE on your phone (Home → QR scanner):", flush=True)
        if not args.no_terminal_qr:
            print_qr(url)
        print(f"QR image: {qr_path}", flush=True)
        print(f"Login URL (if you prefer): {url}", flush=True)

    def on_pin(pin: str) -> None:
        print(f"Enter this PIN on your phone when asked: {pin}", flush=True)

    timeout = max(60, min(3600, int(args.timeout or 600)))
    flow = LoginFlow(timeout=timeout, on_qr=on_qr, on_pin=on_pin)
    page = None
    if getattr(args, "page", False):
        from .login_page import LoginPageServer

        page = LoginPageServer(flow)
        print(f"Login page (open on a separate screen): {page.start()}", flush=True)
        print("It shows the QR large, a countdown, and the PIN after scanning.", flush=True)
    try:
        ok = flow.run()
    finally:
        if page is not None:
            page.stop()
        if os.path.exists(qr_path):
            os.remove(qr_path)  # the QR is a login secret; don't leave it around
    if not ok:
        print(f"Login failed: {flow.error}", file=sys.stderr)
        return 1
    p = flow.profile or {}
    print(f"Logged in as {p.get('displayName')} ({p.get('mid')})" if p else "Logged in.")
    if not flow.e2ee_ready:
        print("Warning: E2EE keys were not captured; encrypted chats won't decrypt.")
    print(f"Session saved to {session_path()} (mode 600).")
    print("Next: run `line-mcp doctor`, then connect your AI app "
          "(`line-mcp setup`, or `line-mcp setup-muse` for Muse).")
    return 0


def cmd_setup_muse(args) -> int:
    """Register the Muse custom connector (connector.yaml + CONNECTOR.md)."""
    from .muse_connector import setup_muse_connector

    try:
        lines = setup_muse_connector(args.dir, force=args.force)
    except RuntimeError as exc:
        print(f"[FAIL] {exc}")
        return 1
    for line in lines:
        print(line)
    print("Next: in Muse, confirm connector search finds LINE (custom.line), "
          "then run a read-only test (line_whoami / line_chats).")
    return 0


def cmd_serve(args) -> int:
    from . import store
    from .server import mcp, start_scheduler

    if store.get_store() is not None:
        store.start_live_sync()
    start_scheduler()  # scheduled sends fire while the server runs
    if getattr(args, "http", False):
        from .http_serve import serve_http

        token = args.token or os.environ.get("LINE_MCP_HTTP_TOKEN") or None
        serve_http(mcp, host=args.host, port=args.port, token=token,
                   allowed_hosts=args.allowed_host or None)
        return 0
    mcp.run()
    return 0


def cmd_ui(args) -> int:
    """LINE-style web UI (one-time token; loopback unless --lan)."""
    import webbrowser

    from . import store
    from .server import start_scheduler
    from .ui import UiServer, print_qr

    if store.get_store() is not None:
        store.start_live_sync()
    start_scheduler()  # scheduled sends fire while the UI runs
    ui = UiServer(port=args.port, lan=args.lan)
    url = ui.url
    print(f"LINE UI: {url}")
    if args.lan:
        print("⚠ --lan: 同じWi-Fi内の端末から開けます。トークンURLを知る人は"
              "誰でも閲覧・（画面承認で）送信できるため、URLを共有せず、"
              "使い終わったら Ctrl+C で必ず止めてください。")
        lan_url = ui.lan_url
        if lan_url:
            print(f"スマホで開くURL: {lan_url}")
            print("スマホのカメラでこのQRを読み取ってください:")
            if not print_qr(lan_url):
                print("(QR表示には qrcode パッケージが必要です。URLを直接入力してください)")
        else:
            print("LANのIPアドレスを特定できませんでした。"
                  "このマシンのIPアドレスを調べて "
                  f"http://<IP>:{ui._server.server_address[1]}/?token=… の形で開いてください。")
    else:
        print("Open it in a browser on THIS machine (loopback only). "
              "スマホから開く場合は line-mcp ui --lan を使ってください。")
    print("Reads never mark anything read; sends need preview + explicit "
          "approval in the page.")
    print("Ctrl+C to stop. The token in the URL is a secret — don't share it.")
    if not args.no_open:
        webbrowser.open(url)
    try:
        ui.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        ui.close()
    return 0


def cmd_outbox(args) -> int:
    """Scheduled-send queue: list / run-due (for cron when serve isn't running)."""
    import json

    from . import outbox as O

    if args.action == "list":
        print(json.dumps(O.list_items(), ensure_ascii=False, indent=1))
        return 0
    from .server import _friendly_errors, _guarded_send

    result = _friendly_errors(lambda: O.run_due(_guarded_send))()
    print(json.dumps(result, ensure_ascii=False))
    return 1 if result.get("failed") else 0


def cmd_doctor(args) -> int:
    """Check everything the server needs, with actionable hints."""
    from .client import find_node, get_api, session_path

    ok = True

    def report(good: bool, label: str, hint: str = "") -> None:
        nonlocal ok
        ok = ok and good
        print(f"[{'ok' if good else 'FAIL'}] {label}" + (f"\n       → {hint}" if hint and not good else ""))

    node = find_node()
    version = ""
    if node:
        try:
            version = subprocess.run(
                [node, "--version"], capture_output=True, text=True, timeout=10
            ).stdout.strip()
        except Exception:
            version = ""
    major = int(version.lstrip("v").split(".")[0]) if version.lstrip("v")[:1].isdigit() else 0
    report(major >= 18, f"Node.js {version or 'not found'} ({node or 'no LINE_NODE / not on PATH'})",
           "Install Node 18+, or set LINE_NODE=/path/to/node (MCP clients often have a minimal PATH).")

    path = session_path()
    exists = os.path.exists(path)
    report(exists, f"Session file {path}", "Run `line-mcp login`.")
    if not exists:
        return 1
    mode = os.stat(path).st_mode & 0o777
    report(mode & 0o077 == 0, f"Session file mode {oct(mode)}", f"chmod 600 {path}")
    try:
        import json
        with open(path, encoding="utf-8") as f:
            session = json.load(f)
        report(isinstance(session, dict) and bool(session),
               "Session file is readable JSON",
               "Session file is corrupt — run `line-mcp login` again. / "
               "セッションファイルが壊れています。再ログインしてください。")
    except Exception as exc:
        report(False, f"Session file is readable JSON ({exc})",
               "Session file is corrupt — run `line-mcp login` again. / "
               "セッションファイルが壊れています。再ログインしてください。")
    for var in ("LINE_MAX_SENDS_PER_MIN", "LINE_MCP_POLL_SECONDS"):
        raw = os.environ.get(var)
        if raw:
            try:
                float(raw)
                report(True, f"{var}={raw}")
            except ValueError:
                report(False, f"{var}={raw!r} is not a number",
                       f"Fix or unset {var}; the server falls back to its default.")

    try:
        api = get_api()
        p = api.get_profile()
        report(True, f"Logged in as {p.get('displayName')} ({p.get('mid')})")
        report(api.e2ee.is_ready(), "E2EE (Letter Sealing) keys loaded",
               "Encrypted chats won't decrypt — run `line-mcp login` again.")
    except Exception as exc:
        report(False, f"LINE API call failed: {exc}", "Run `line-mcp login` again.")

    from . import store

    if store.enabled():
        try:
            st = store.get_store()
            db = store.db_path()
            db_mode = os.stat(db).st_mode & 0o777 if os.path.exists(db) else 0
            report(db_mode & 0o077 == 0, f"Local message store {db}: {st.stats()}",
                   f"chmod 600 {db} (it holds decrypted message text)")
        except Exception as exc:
            report(False, f"Local message store unreadable: {exc}",
                   "Check LINE_MCP_DB / disk space, or set LINE_MCP_STORE=off. / "
                   "ローカルストアを読めません。保存先と空き容量を確認してください。")
    else:
        print("[--] Local message store disabled (LINE_MCP_STORE=off)")
    print("All good." if ok else
          "Fix the FAIL line(s) above, then run `line-mcp doctor` again. "
          "Login help: `line-mcp login --page` shows the QR large on a "
          "separate screen with a countdown and PIN.")
    return 0 if ok else 1


def cmd_install(args) -> int:
    from . import install as I

    spec = I.server_spec(use_uvx=args.uvx)
    if args.print:
        print(I.manual_snippet(spec))
        return 0
    keys = list(I.CLIENTS) if args.all else args.clients
    if not keys:
        found = I.detected()
        print("Detected clients: " + (", ".join(c.key for c in found) or "none"))
        print("Usage: line-mcp install <client> [...] | --all | --print")
        print("Clients: " + ", ".join(I.CLIENTS))
        return 0
    rc = 0
    for key in keys:
        c = I.CLIENTS.get(key)
        if c is None:
            print(f"[FAIL] unknown client {key!r} (choose from: {', '.join(I.CLIENTS)})")
            rc = 1
            continue
        try:
            msg = c.install(spec, remove=args.remove)
            print(f"[ok] {c.label}: {msg}" + ("" if args.remove else f" — {c.restart_hint}"))
        except Exception as exc:
            print(f"[FAIL] {c.label}: {exc}")
            rc = 1
    return rc


def cmd_setup(args) -> int:
    """Guided first run: check Node, log in, register with detected clients."""
    from . import install as I
    from .client import find_node, session_path

    print("line-mcp setup\n")
    node = find_node()
    if not node:
        print("[FAIL] Node.js 18+ is required (LINE's request signing runs in Node).")
        print("       Install it from https://nodejs.org/ and run `line-mcp setup` again.")
        return 1
    print(f"[ok] Node.js: {node}")
    if os.path.exists(session_path()):
        print(f"[ok] Already logged in ({session_path()})")
    else:
        print("\nStep 1 — log in to LINE (your phone stays logged in):")
        login_args = argparse.Namespace(timeout=600, no_terminal_qr=False, page=False)
        if cmd_login(login_args) != 0:
            return 1
    found = I.detected()
    if not found:
        print("\nNo MCP clients detected. Add this to your client's MCP config:\n")
        print(I.manual_snippet())
        return 0
    print("\nStep 2 — connect your apps:")
    spec = I.server_spec()
    for c in found:
        answer = "y" if args.yes else input(f"  Add to {c.label}? [Y/n] ").strip().lower()
        if answer in ("", "y", "yes"):
            try:
                print(f"  [ok] {c.install(spec)} — {c.restart_hint}")
            except Exception as exc:
                print(f"  [FAIL] {c.label}: {exc}")
    print("\nDone. Try asking: \"What did I miss on LINE today?\"")
    return 0


def main() -> None:
    parser = argparse.ArgumentParser(prog="line-mcp", description=__doc__)
    sub = parser.add_subparsers(dest="command", required=True)
    login = sub.add_parser("login", help="QR login; saves session tokens")
    login.add_argument("--timeout", type=int, default=600,
                       help="seconds to keep offering fresh QR codes (default 600)")
    login.add_argument("--no-terminal-qr", action="store_true",
                       help="don't draw the QR in the terminal (image file only)")
    login.add_argument("--page", action="store_true",
                       help="serve a large-QR login page on 127.0.0.1 "
                            "(countdown + PIN; open on a separate screen)")
    serve = sub.add_parser(
        "serve", help="Run the MCP server over stdio "
                      "(--http for Streamable HTTP + Bearer auth)")
    serve.add_argument("--http", action="store_true",
                       help="serve Streamable HTTP instead of stdio, for "
                            "remote/phone hosts via an HTTPS tunnel "
                            "(docs/remote-phone.md); Bearer token required")
    serve.add_argument("--host", default="127.0.0.1",
                       help="HTTP bind host (default 127.0.0.1; keep it "
                            "loopback and let the tunnel face the internet)")
    serve.add_argument("--port", type=int, default=8765,
                       help="HTTP port (default 8765)")
    serve.add_argument("--token", default=None,
                       help="Bearer token for --http (default: generated "
                            "fresh each run and shown once; or set "
                            "LINE_MCP_HTTP_TOKEN)")
    serve.add_argument("--allowed-host", action="append", default=[],
                       metavar="HOST",
                       help="extra Host allowed through DNS-rebinding "
                            "protection — your tunnel hostname; repeatable")
    ui = sub.add_parser(
        "ui", help="LINE-style web UI (127.0.0.1 by default; --lan for phone)")
    ui.add_argument("--port", type=int, default=0,
                    help="port to bind on 127.0.0.1 (default: random)")
    ui.add_argument("--no-open", action="store_true",
                    help="don't open the browser automatically")
    ui.add_argument("--lan", action="store_true",
                    help="also serve on the LAN so a phone on the same "
                         "Wi-Fi can open it (token URL + QR printed; "
                         "anyone on the network with the URL can use it — "
                         "stop with Ctrl+C when done)")
    outbox = sub.add_parser(
        "outbox", help="Scheduled-send queue (list / run-due); scheduled "
                       "messages only send while serve runs or run-due is called")
    outbox.add_argument("action", choices=["list", "run-due"])
    sub.add_parser("doctor", help="Check Node.js, the session and E2EE keys")
    muse = sub.add_parser("setup-muse",
                          help="Register the Muse custom connector "
                               "(connector.yaml + CONNECTOR.md)")
    muse.add_argument("--dir", default=None,
                      help="connector directory "
                           "(default ~/workspace/custom-connectors/custom.line)")
    muse.add_argument("--force", action="store_true",
                      help="overwrite registration files that differ")
    setup = sub.add_parser("setup", help="Guided first run: log in and connect your MCP apps")
    setup.add_argument("-y", "--yes", action="store_true", help="add to every detected client without asking")
    for name, helptext in (("install", "Add line-mcp to MCP clients"), ("uninstall", "Remove line-mcp from MCP clients")):
        p = sub.add_parser(name, help=helptext)
        p.add_argument("clients", nargs="*", help="claude-desktop, claude-code, codex, cursor, windsurf, vscode, gemini")
        p.add_argument("--all", action="store_true", help="every supported client")
        p.add_argument("--uvx", action="store_true", help="launch via uvx from GitHub instead of this Python")
        p.add_argument("--print", action="store_true", help="print a JSON config snippet instead")
    args = parser.parse_args()
    if args.command == "login":
        sys.exit(cmd_login(args))
    if args.command == "doctor":
        sys.exit(cmd_doctor(args))
    if args.command == "setup-muse":
        sys.exit(cmd_setup_muse(args))
    if args.command == "setup":
        sys.exit(cmd_setup(args))
    if args.command == "ui":
        sys.exit(cmd_ui(args))
    if args.command == "outbox":
        sys.exit(cmd_outbox(args))
    if args.command in ("install", "uninstall"):
        args.remove = args.command == "uninstall"
        sys.exit(cmd_install(args))
    sys.exit(cmd_serve(args))


if __name__ == "__main__":
    main()
