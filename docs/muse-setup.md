# Muse への導入手順（line-mcp）

Muse に個人LINEを繋ぎ、「大切なメッセージを拾って伝える」読み取り中心の運用にするための一続きの手順。**clone／インストールだけでは Muse のコネクタ登録はされず、定期確認が「コネクタが見つからない」として静かに失敗する。** 手順4の登録と手順5の検索確認まで必ず行うこと。

> **スマホ中心が本命。** ほとんどの人はLINEをスマホでしか使っておらず、PCのブラウザを開いて確認する運用は続かない。Muse ユーザーの本命UIは、スマホの Muse アプリ内で開ける LINE調の Space（「LINE司令塔」）である。導入が終わったら手順7で Muse にその Space を作らせること。PCで `line-mcp ui --lan` を動かしてスマホから開く形は、PCが起動している間だけ使える**補助**であり、本命ではない。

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

## 7. スマホUI（Space「LINE司令塔」）を Muse に作らせる【本命】

手順1〜6が終わったら、スマホの Muse アプリで開ける LINE調UI を Space として作る。ユーザー（または導入を担当する Muse）は、チャットで次のように頼む：

```text
LINE調のスマホUI（Space「LINE司令塔」）を作ってください。
- 未読要約・重要候補・返信漏れをスマホ1画面で見られること
- チャット一覧（未読バッジ）→会話表示、返信案の提示
- 送信はプレビュー→私の明示承認→送信。承認なしに送らないこと
- 送信予約・テンプレートも操作できること
- 読み取りで既読を付けないこと
```

Space はこのコネクタ（`custom.line`）の読み取りツール（`line_unread_summary`、`line_important`、`line_digest`、`line_unanswered`、`line_read` 等）を土台にする。スマホで開いて実際に見えることまで確認してから「使える」と言うこと（PCのブラウザでしか開けない画面は未完成）。

運用の原則：

- **定期確認**：朝・昼・夕などユーザーが決めた頻度で確認し、大切な新着だけを短く知らせる。何もなければ静かにする。接続・確認に失敗したときは静かにせず、失敗を知らせる。初回は実際に届くかまで確認する。
- **送信承認**：送信・既読（`line_mark_read`）・送信予約の実行は、宛先と本文を提示してユーザーの明示承認を得てから1回だけ。Space 上でもチャットでも同じ。自動返信はしない。
- **既読を付けない**：要約・一覧・会話表示などの読み取りで既読を付けない。

## 紹介するとき

- 紹介文のURLは、改良が入ったブランチ／リリースを指すこと。改良前のトップページを渡すと、相手が同じ壁（コネクタ登録漏れ・ログイン画面）で詰まる。
- 紹介文では、スマホの Muse アプリ内で開ける Space（手順7）が本命で、PCは導入時だけ、と伝える。PCでUIを動かし続ける前提の紹介はしない。
- 非公式であることとアカウント制限リスクを一文入れる。

## LINE調ローカルUI（補助・PC用）

本命は手順7の Space。以下は PC が起動している間に使う補助UI。

```bash
~/workspace/custom-connectors/custom.line/venv/bin/line-mcp ui
```

- ワンタイムトークン付きURLが表示され、ブラウザが開く。既定は `127.0.0.1` のみで待ち受けるため、同じマシンのブラウザで開くこと。トークン入りURLは秘密として扱い、共有しない。
- **スマホから開く場合**は明示的に `--lan` を付ける: `line-mcp ui --lan`。同じWi-Fi内のスマホで開けるURLとQRコードが表示されるので、スマホのカメラでQRを読み取る。⚠ 同じネットワークの人は、トークンURLを知れば誰でも閲覧・（画面承認で）送信できる（平文HTTP）。信頼できる自宅Wi-Fiでのみ使い、URLを共有せず、使い終わったら Ctrl+C で必ず止めること。
- 外出先から開きたい場合は、ポートをインターネットに公開せず、Tailscale等のプライベートネットワーク経由（`--lan` + Tailscaleのアドレス）を使う。Cloudflare Tunnel等の公開トンネルは、LINEセッションが公開URLの先に置かれるため非推奨。
- チャット一覧（未読バッジ）、会話表示、未読要約・重要候補、送信予約・テンプレート操作ができる。読み取りで既読は付かない。
- 送信はプレビュー→画面での明示承認を経て、MCPツールと同じレート制限・制限時クールダウンを通る。送信予約はUI（またはMCPサーバー）起動中に送信される。
