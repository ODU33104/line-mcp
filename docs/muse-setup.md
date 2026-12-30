# Muse への導入手順（line-mcp）

Muse に個人LINEを繋ぎ、「大切なメッセージを拾って伝える」読み取り中心の運用にするための一続きの手順。**clone／インストールだけでは Muse のコネクタ登録はされず、定期確認が「コネクタが見つからない」として静かに失敗する。** 手順4の登録と手順5の検索確認まで必ず行うこと。

> **スマホ中心が本命。** ほとんどの人はLINEをスマホでしか使っておらず、PCのブラウザを開いて確認する運用は続かない。LINE調UIは MCP Apps（SEP-1865）として**サーバー自体に同梱**されている（`ui://line/dashboard`）。MCP Apps対応ホストでは、チャットで `line_dashboard` を呼ぶだけでスマホのチャット内にそのままUIが開く。**各自がAIにUIを作らせる必要はない。** PCで `line-mcp ui --lan` を動かしてスマホから開く形は補助。

> **非公式ツール。** LY Corporation 非公認で、アカウント制限・停止のリスクがある。導入前にユーザーがリスクを理解し承認していること。既定は読み取り中心：送信・既読（`line_mark_read`）はユーザーの明示承認時のみ。

## 1. 導入

```bash
mkdir -p ~/workspace/custom-connectors/custom.line
cd ~/workspace/custom-connectors/custom.line
git clone <このリポジトリのURL> line-mcp
python3 -m venv venv
venv/bin/pip install -e ./line-mcp
```

要件：Node.js 18+、Python 3.10+。

## 2. ログイン（QR＋PIN）

生成前にユーザーへ伝えること：

- QRは**別画面**（PC等）に表示し、スマホのLINEカメラ（ホーム → QRスキャナー）で**直接**スキャンする。QR画像の読み取りはLINE側でブロックされ、同じスマホ画面のQRは読めない。
- QRの有効期限は約2〜3分。切れても新しいQRが自動で出る（全体約10分）。慌てず、スクリーンショットもしない。
- スキャン後、PIN入力を求められたら表示されたPINを入力する。
- 成功の目印：`Logged in as ...` と表示され、手順3の `doctor` が全項目 ok。

```bash
~/workspace/custom-connectors/custom.line/venv/bin/line-mcp login --page
```

`--page` はQRを大きく表示するローカルページ（127.0.0.1のみ、ワンタイムトークン付きURL、期限カウントダウン・PIN表示付き）を出す。QR・PINはログイン秘密情報なので外部に置かず、共有しない。終了時にQR画像・ページは消える。

## 3. 状態確認

```bash
~/workspace/custom-connectors/custom.line/venv/bin/line-mcp doctor
```

Node・セッション権限・ログイン・E2EE鍵・ローカルストアを確認する。FAIL があれば案内に従って直し、再度実行する。

## 4. コネクタ登録（ここを飛ばすと定期確認が静かに失敗する）

```bash
~/workspace/custom-connectors/custom.line/venv/bin/line-mcp setup-muse
```

`~/workspace/custom-connectors/custom.line/` に `connector.yaml` と `CONNECTOR.md` を配置する（冪等。既存ファイルがテンプレートと異なる場合は上書きせず失敗するので、内容を確認してから `--force` を付ける）。リポジトリ内の `templates/muse/` が同じテンプレート、`scripts/setup-muse-connector.py` でも同じことができる。

## 5. 検索確認と読み取りテスト

- Muse のコネクタ検索で「LINE」が見つかり、`custom.line` として表示されることを確認する。見つからなければ手順4の配置先・ファイル名を見直す。
- MCP stdio で `line_whoami` と `line_chats(limit=10)` を実行し、読み取りできること・既読が付かないことを確認する。

```bash
~/workspace/custom-connectors/custom.line/venv/bin/line-mcp serve   # MCP stdio
```

## 6. 定期確認（cron）を作る場合

- 頻度・対象・重要度の基準はユーザーの指定どおりにし、源ごとに分けて書く（例：LINEは朝・昼・夕、大切な新着だけ）。
- cron 本文には具体的に書く：コネクタ文書のパス、起動コマンド、使うツール（`line_unread_summary`、`line_important`、必要なら `line_digest` / `line_read`）、対象期間（目安12時間以内）、通知系公式アカウントの宣伝は除くこと。
- **接続・確認に失敗した場合は静かにせず、失敗したことをユーザーに知らせる**と明記する。
- 最初の実行結果が実際にユーザーへ届くかまで確認してから「設定完了」と言う。何もなければ静かにする運用でも、初回は届くことの確認が要る。

cron 本文例：

```text
LINEを確認し、大切なことだけユーザーに短く伝える。何もなければ何も送らない。
- コネクタ文書 ~/workspace/custom-connectors/custom.line/CONNECTOR.md を読む。
- MCPサーバー ~/workspace/custom-connectors/custom.line/venv/bin/line-mcp serve を
  stdioで起動し、line_unread_summary と line_important で大切そうなものを拾い、必要なら line_digest / line_read で、
  前回確認以降（目安12時間以内）の未読・大切そうな新着（返信要、予定、
  家族・仕事に関わるもの）を確認する。読み取りのみ、既読を付けない、送信しない。
  通知系公式アカウントの宣伝は除く。
- 接続に失敗した場合は、失敗したことをユーザーに伝える（静かにしない）。
```

## 7. スマホUI【本命はSpace「LINE司令塔」】

**Museユーザー向けは、Museアプリ内のSpace「LINE司令塔」が本命。** スマホで
そのまま開けて、未読要約・大切そうなメッセージ・トーク一覧・会話表示・
返信承認・予約送信まで1画面で操作できる。導入時にSpaceを用意し、スマホで
実際に開いて見えることまで確認すること。

あわせて、UIはMCP Appsとしてもサーバーに同梱されている
（`ui://line/dashboard`）。Claudeスマホアプリ等のMCP Apps対応ホストでは、
HTTPSリモート接続（`line-mcp serve --http` + トンネル、
[remote-phone.md](remote-phone.md)）経由でチャット内に描画される。

UIはサーバーに同梱済み。導入が終わったら、チャットで「LINEのダッシュボード開いて」と頼む（`line_dashboard` ツール）だけで、MCP Apps（SEP-1865 / `io.modelcontextprotocol/ui`）対応ホストではスマホのチャット内にLINE調UI（未読要約・大切そうなメッセージ・チャット一覧・会話表示・返信・送信予約）がそのまま描画される。各自がSpace等を作らせる必要はない。

- 未対応ホストでは同じデータがテキスト／構造化結果で返る（後方互換）。その場合は要約をチャットで伝える運用にする。
- UI内の送信はプレビュー→画面での明示承認→`line_send`。承認なしに送らない。読み取りで既読は付けない（UIに既読操作はない）。
- スマホで実際に開いて見えることまで確認してから「使える」と言うこと（PCのブラウザでしか開けない画面は未完成）。

運用の原則：

- **定期確認**：朝・昼・夕などユーザーが決めた頻度で確認し、大切な新着だけを短く知らせる。何もなければ静かにする。接続・確認に失敗したときは静かにせず、失敗を知らせる。初回は実際に届くかまで確認する。
- **送信承認**：送信・既読（`line_mark_read`）・送信予約の実行は、宛先と本文を提示してユーザーの明示承認を得てから1回だけ。UI上でもチャットでも同じ。自動返信はしない。
- **既読を付けない**：要約・一覧・会話表示などの読み取りで既読を付けない。

## 紹介するとき

- 紹介文のURLは、改良が入ったブランチ／リリースを指すこと。改良前のトップページを渡すと、相手が同じ壁（コネクタ登録漏れ・ログイン画面）で詰まる。
- 紹介文では、UIはサーバー同梱で、対応ホストのスマホのチャット内でそのまま開ける（手順7）こと、各自UIを作る必要はないこと、PCは導入時だけ、と伝える。PCでUIを動かし続ける前提の紹介はしない。
- 非公式であることとアカウント制限リスクを一文入れる。

## LINE調ローカルUI（補助・PC用）

本命は手順7の同梱ダッシュボード。以下は PC が起動している間に使う補助UI。

```bash
~/workspace/custom-connectors/custom.line/venv/bin/line-mcp ui
```

- ワンタイムトークン付きURLが表示され、ブラウザが開く。既定は `127.0.0.1` のみで待ち受けるため、同じマシンのブラウザで開くこと。トークン入りURLは秘密として扱い、共有しない。
- **スマホから開く場合**は明示的に `--lan` を付ける: `line-mcp ui --lan`。同じWi-Fi内のスマホで開けるURLとQRコードが表示されるので、スマホのカメラでQRを読み取る。⚠ 同じネットワークの人は、トークンURLを知れば誰でも閲覧・（画面承認で）送信できる（平文HTTP）。信頼できる自宅Wi-Fiでのみ使い、URLを共有せず、使い終わったら Ctrl+C で必ず止めること。
- 外出先から開きたい場合は、ポートをインターネットに公開せず、Tailscale等のプライベートネットワーク経由（`--lan` + Tailscaleのアドレス）を使う。Cloudflare Tunnel等の公開トンネルは、LINEセッションが公開URLの先に置かれるため非推奨。
- チャット一覧（未読バッジ）、会話表示、未読要約・重要候補、送信予約・テンプレート操作ができる。読み取りで既読は付かない。
- 送信はプレビュー→画面での明示承認を経て、MCPツールと同じレート制限・制限時クールダウンを通る。送信予約はUI（またはMCPサーバー）起動中に送信される。
