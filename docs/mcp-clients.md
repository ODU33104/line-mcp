# MCPクライアント設定例（汎用）

line-mcp は stdio トランスポートのMCPサーバー（名前 `line-personal`）。どのAIアプリでも、起動コマンドを登録すれば繋がる。

> **非公式ツール。** LY Corporation 非公認、アカウント制限・停止のリスクあり。既定は読み取り中心で、送信・既読はユーザーの明示承認時のみ（write ツールはクライアント側でも承認を求める設定にする）。

## まずログイン

どのクライアントでも、先に一度ログインしておくとスムーズ：

```bash
uv tool install git+https://github.com/itsloukman/line-mcp   # または pipx / cloneして pip install -e .
line-mcp login --page   # QRを別画面に大きく表示（カウントダウン・PIN付き）
line-mcp doctor         # 全項目 ok を確認
```

QRは別画面に表示してスマホのLINEカメラで直接スキャンする（画像取込はブロックされる）。有効期限は約2〜3分で、切れても新しいQRが自動で出る。

## 自動登録（対応クライアント）

```bash
line-mcp setup                    # 検出したアプリへ対話的に登録
line-mcp install codex cursor     # 個別指定
line-mcp install --all
line-mcp uninstall cursor
line-mcp install --print          # 他クライアント用JSONスニペットを表示
```

対応：Claude Desktop、Claude Code、OpenAI Codex、Cursor、Windsurf、VS Code、Gemini CLI。既存設定はマージされ、上書きされず `*.bak-line-mcp` にバックアップされる。

## 手動設定

起動コマンドは共通：`line-mcp serve`（インストール済みの場合）。未インストールなら `uvx --from git+https://github.com/itsloukman/line-mcp line-mcp serve`。

### JSON形式（Claude Desktop / Cursor / Windsurf / Gemini CLI など）

設定ファイル：`claude_desktop_config.json`、`~/.cursor/mcp.json`、`~/.codeium/windsurf/mcp_config.json`、`~/.gemini/settings.json` など。

```json
{
  "mcpServers": {
    "line-personal": {
      "command": "uvx",
      "args": ["--from", "git+https://github.com/itsloukman/line-mcp", "line-mcp", "serve"]
    }
  }
}
```

GUIアプリは最小限の `PATH` で起動するため、`uvx` が見つからなければ絶対パス（`which uvx`）を使う。Node が見つからない場合は `env` に `LINE_NODE=/absolute/path/to/node` を足す。

### VS Code（`mcp.json`）

```json
{
  "servers": {
    "line-personal": {
      "type": "stdio",
      "command": "uvx",
      "args": ["--from", "git+https://github.com/itsloukman/line-mcp", "line-mcp", "serve"]
    }
  }
}
```

### Claude Code

```bash
claude mcp add --scope user line-personal -- uvx --from git+https://github.com/itsloukman/line-mcp line-mcp serve
```

### OpenAI Codex（`~/.codex/config.toml`）

```toml
[mcp_servers.line-personal]
command = "uvx"
args = ["--from", "git+https://github.com/itsloukman/line-mcp", "line-mcp", "serve"]
```

### Muse

コネクタ登録（`connector.yaml` + `CONNECTOR.md` の配置）まで含めた手順は [muse-setup.md](muse-setup.md) を参照。登録を飛ばすと定期確認が静かに失敗する。

## 接続確認

登録後、クライアントを再起動して `line_whoami`（プロフィール・E2EE状態）と `line_chats(limit=10)`（最近のチャット・未読数）が返ることを確認する。読み取りでは既読は付かない。

## スマホUI（MCP Apps同梱）

LINE調UIはサーバー自体に同梱されている（MCP Apps / SEP-1865、`io.modelcontextprotocol/ui`）。
`line_dashboard` ツールに `_meta.ui.resourceUri = ui://line/dashboard` が付き、
UI本体は `text/html;profile=mcp-app` のリソースとして配信される。

- MCP Apps対応ホスト（スマホのAIアプリ含む）では、チャットで「LINEのダッシュボード開いて」と
  頼むだけで、チャット内にUIが描画される。各自がUIを作ったりホスティングしたりする必要はない。
- UI内では未読要約・大切そうなメッセージ・チャット一覧・会話表示ができ、返信は
  プレビュー→画面での明示承認→送信。読み取りで既読は付かない。
- 未対応ホストでは同じデータがテキスト／構造化結果で返る（後方互換）。

## スマホのClaudeアプリから使う（リモート接続）

ClaudeのスマホアプリはMCP Apps描画に対応するが、リモート（HTTPS）の
MCPサーバーにしか接続できない。`line-mcp serve --http --port 8765`
（Streamable HTTP、Bearerトークン必須、既定 `127.0.0.1` バインド）を
Cloudflare Tunnel等のHTTPSトンネルで公開し、Claude web/desktopで
カスタムコネクタとして追加すると、スマホアプリにも現れて
`line_dashboard` の同梱UIがチャット内に開く。手順とセキュリティ警告は
[remote-phone.md](remote-phone.md) を参照。Museユーザー向けは
Museアプリ内のSpace「LINE司令塔」が本命。
