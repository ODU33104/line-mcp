"""Muse custom-connector registration (connector.yaml + CONNECTOR.md).

Muse discovers custom connectors from
``~/workspace/custom-connectors/custom.<name>/connector.yaml`` beside a
``CONNECTOR.md``. Cloning/installing line-mcp alone does not create that
registration, so scheduled checks silently fail to find the connector.
``line-mcp setup-muse`` writes both files idempotently: identical files are
left alone, differing files are never overwritten without ``--force``.

The canonical template text lives here (so it ships inside the package);
``templates/muse/`` in the repo mirrors it for humans, and a test keeps the
two in sync.
"""

from __future__ import annotations

import os

CONNECTOR_YAML = """\
id: "custom.line"
title: "LINE"
description: "Read the user's personal LINE messages via the unofficial line-mcp companion-device login; read-centred, sending and marking read only with explicit approval."
include_in_prompt: true
require_auth: false
aliases: ["line-mcp"]
"""

CONNECTOR_MD = """\
# LINE（custom.line）— 非公式 line-mcp

個人LINEアカウントをサブデバイス（companion device）としてログインし、MCP経由で読み取るためのカスタムコネクタ。「大切なメッセージを拾って伝える」読み取り中心の運用を前提とする。

> **警告：非公式クライアント。** line-mcp は LY Corporation 非公認で、LINE Chrome拡張のプロトコルを再現した okline 上に構築されている。LINEの規約に反する可能性があり、**アカウント制限・停止のリスク**がある。導入前にユーザーがこのリスクを理解し、承認していること。利用は人間らしい頻度に留め、大量・高速なアクセスをしない。アカウント制限の兆候があれば直ちに利用を止めてユーザーに報告する。

## 導入場所

| 項目 | パス / 値 |
|---|---|
| コネクタディレクトリ | `~/workspace/custom-connectors/custom.line/` |
| line-mcp リポジトリ（clone） | `~/workspace/custom-connectors/custom.line/line-mcp/` |
| Python venv | `~/workspace/custom-connectors/custom.line/venv/` |
| 実行ファイル | `~/workspace/custom-connectors/custom.line/venv/bin/line-mcp` |
| セッション | `~/.line-mcp/session.json`（mode 600、ディレクトリ mode 700） |
| ローカルメッセージDB | `~/.line-mcp/messages.db`（mode 600） |
| 要件 | Node.js 18+、Python 3.10+ |

`session.json` にはセッショントークンと E2EE（Letter Sealing）秘密鍵、`messages.db` には復号済みメッセージ本文が平文で入る。**どちらも秘密情報として扱い、共有・コミット・外部送信しない。** ログイン用QR画像・ログインログも残さない（使用後に削除する）。

## 起動方法（MCP stdio）

```bash
~/workspace/custom-connectors/custom.line/venv/bin/line-mcp serve
```

- MCPサーバー名 `line-personal`、stdio トランスポート。
- 状態確認：`~/workspace/custom-connectors/custom.line/venv/bin/line-mcp doctor`

## 運用ルール（読み取り中心）

- **既定は読み取りのみ。** 未読チェック・要約・検索など、大切なことを拾ってユーザーに伝える用途に使う。読み取りツールは既読を付けない。
- **送信系ツールはユーザーの明示承認時のみ。** 送信先と本文（またはアクション内容）を事前に提示し、承認を得てから1回だけ実行する。`line_mark_read` は既読通知を相手に送るため送信系と同等に扱う。
- 取得は必要最小限に留める（件数制限を付け、本文の大量取得を避ける）。

### 読み取りツール

`line_whoami`、`line_chats(limit)`、`line_read(chat_id, count)`、`line_get_chat`、`line_contact_chats`、`line_last_interaction`、`line_message_context`、`line_search_messages(query)`、`line_sync_history`、`line_new_messages(since_minutes)`、`line_unread_summary`、`line_digest(since_minutes)`、`line_important(since_minutes)`、`line_reply_context(chat_id)`、`line_extract_schedule(since_minutes)`、`line_reminders(since_minutes)`、`line_unanswered(min_age_hours)`、`line_note_get`、`line_note_list`、`line_wait_for_message`、`line_read_receipts`、`line_find_contact`、`line_groups`、`line_group_members`、`line_get_image`、`line_download_media`、`line_preview_send`、`line_scheduled_list`、`line_template_list`

### 送信系ツール（要・明示承認）

`line_send`、`line_send_file`、`line_send_voice`、`line_send_sticker`、`line_react`、`line_unreact`、`line_unsend`、`line_mark_read`、`line_schedule_send`、`line_scheduled_run_due`、`line_send_template`（予約送信はサーバー起動中または `line-mcp outbox run-due` 実行時のみ送信される。停止中は送れない）

### ログイン系ツール

`line_login_start`（QRを返す）、`line_login_status`（進捗とPIN）

## ログイン・再ログイン

```bash
~/workspace/custom-connectors/custom.line/venv/bin/line-mcp login --page
```

- `--page` はQRを大きく表示するローカルページ（127.0.0.1のみ、ワンタイムトークン付きURL）を開く。期限カウントダウンとPIN表示付き。
- **QR画像の読み取り（写真ライブラリからの取込）はLINE側でブロックされる。** QRをPCなど別画面に表示し、スマホのLINEカメラ（ホーム → QRスキャナー）で直接スキャンすること。同じスマホ画面のQRは読めない。
- QRの有効期限は約2〜3分。期限切れの場合は新しいQRが自動で出る（全体で約10分）。
- スキャン後、スマホにPIN入力画面が出たら、表示されるPINを入力する。
- 完了後、QR画像・ログは削除する。`doctor` で全項目 ok を確認する。

## 制約・注意

- サブデバイスに提供される履歴は直近約2週間分のみ。
- スタンプ送信は所有パックのみ。E2EEグループの初回鍵作成など一部操作は失敗する場合がある。
- 定期確認（cron等）で使う場合は、失敗時に静かにせずユーザーへ知らせること。手順は line-mcp リポジトリの `docs/muse-setup.md` を参照。

- スマホUIはサーバー同梱（MCP Apps、`ui://line/dashboard`）。対応ホストでは `line_dashboard` でチャット内に開く。各自UIを作らせる必要はない。未対応ホストではテキスト結果。
"""

FILES = {"connector.yaml": CONNECTOR_YAML, "CONNECTOR.md": CONNECTOR_MD}

DEFAULT_DIR = os.path.join("~", "workspace", "custom-connectors", "custom.line")


def setup_muse_connector(directory: str | None = None, *, force: bool = False) -> list[str]:
    """Write connector.yaml + CONNECTOR.md into ``directory`` idempotently.

    Returns one human-readable line per file. Raises RuntimeError listing
    differing files when they exist and ``force`` is false (nothing is
    written in that case, so a half-updated registration cannot happen).
    """
    target = os.path.expanduser(directory or DEFAULT_DIR)
    differing = []
    for name, content in FILES.items():
        path = os.path.join(target, name)
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                if f.read() != content:
                    differing.append(name)
    if differing and not force:
        raise RuntimeError(
            "existing file(s) differ from the template: "
            + ", ".join(differing)
            + f" in {target}. Re-run with --force to overwrite."
        )
    os.makedirs(target, exist_ok=True)
    lines = []
    for name, content in FILES.items():
        path = os.path.join(target, name)
        if os.path.exists(path) and not force:
            lines.append(f"[ok] {path} (already up to date)")
            continue
        with open(path, "w", encoding="utf-8") as f:
            f.write(content)
        lines.append(f"[ok] {path} (written)")
    return lines
