# Multicaセルフホスト版：分析データ外部送信コード削除キット

対象: `multica-ai/multica` のコミット `0ab6397e7bcb02bd20421d05b39d40a2ce02a88d` のセルフホスト用ソース。別コミットや適用済みブランチには適用できません。

> **状態**：固定コミットの全ソースを一時ディレクトリに展開し、参照走査と変換をテスト済み。Git の対象・変更状態の確認は模擬しており、実際のクリーンなチェックアウトでの適用、変更後のGo/TypeScriptテスト、Dockerビルド、実機ネットワーク試験は未実施です。既存の本番サーバーへ直接適用しないでください。

## 目的と対象

| 外部送信 | 公開コードの入口 | 変更 |
|---|---|---|
| Multica独自の一日一回の集計 | `server/cmd/server/main.go` → `selfhosttelemetry.New`/`Worker.Run` | 入口と起動処理を削除、`server/internal/selfhosttelemetry/`のGoソースを削除 |
| PostHogイベント送信 | `server/cmd/server/main.go` → `analytics.NewFromEnv()` → `NewPostHogClient` | 実行入口を`NoopClient`に固定。`NewFromEnv`自体もno-op化し、PostHog HTTP sender `posthog.go`と送信テストを削除 |
| PostHogブラウザー/デスクトップ送信 | `/api/config` → `packages/core/analytics` → `posthog-js` | APIからキーを返さず、フロントのSDK import・依存関係・イベント/例外送信処理を除去 |
| AIクローラー訪問情報のPostHog送信 | `packages/core/ai-traffic` | PostHog設定と送信処理を無効化。ローカルの訪問ログは維持 |
| テレメトリー専用の日次委任記録 | `RecordMemberActivity` | 有効化の代入を削除。既定値`false`のまま。API用の追跡コードを物理削除する変更は含まない |
| Prometheus内部メトリクス | `server/internal/metrics` | **維持**。signup source用のファーストパーティCookieも維持（ネットワーク外部送信とは別） |
| 一般のWeb UI/タスク/Git/LLM通信 | 各機能 | **維持** |

`GOOGLE_ANALYTICS_ID` で任意に有効化するGoogle Analytics連携は**削除対象外**です。環境変数が空なら既定では無効です。

データベースの既存マイグレーション・生成コード・テーブルは**削除しません**。既存テーブルやレコードの自動削除はデータ破壊につながり得るため、別途バックアップ後に判断してください。

## 適用方法

1. **対象コミットを固定したクリーンな作業ブランチ**を用意する。異なるコミットでは安全のため停止します。

   ```bash
   git clone https://github.com/multica-ai/multica.git
   cd multica
   git switch --detach 0ab6397e7bcb02bd20421d05b39d40a2ce02a88d
   git switch -c privacy/no-analytics
   git rev-parse HEAD
   ```

   `git rev-parse HEAD` が `0ab6397e7bcb02bd20421d05b39d40a2ce02a88d` と一致することを確認してください。ブランチ作成やチェックアウトは、環境の権限と運用方針に従って行います。

2. このキットの`apply_multica_no_telemetry.py`を用意する。まず書き込みなしで差分を確認する。

   ```bash
   python3 apply_multica_no_telemetry.py --repo ./multica
   ```

   ※カレントディレクトリが対象のGitチェックアウトのルートなら`--repo .`と指定する。今回のマージ済みブランチには再実行しない。

   スクリプト自体のローカルテストは、対象コミットのGitオブジェクトが利用可能な環境で `python3 -I -B test_patch_tool.py` を実行する。

3. 変更内容に問題がなければ適用する。

   ```bash
   python3 apply_multica_no_telemetry.py --repo . --apply
   git diff --stat
   git diff --check
   git diff
   ```

   **安全策**：公開ソースと一致しない変更箇所や追加されたGo参照を検出したときは、スクリプトが処理を中断する。対象ファイルに未コミットの変更がある場合も中断する。

4. **Goのコンパイル/単体テスト**（`server`サブディレクトリから）:

   ```bash
   cd server
   gofmt -w cmd/server/main.go internal/analytics/client.go internal/analytics/client_test.go internal/handler/config.go internal/handler/config_test.go
   go test ./internal/analytics ./internal/handler ./cmd/server
   go test ./...  # 時間・環境依存の大きいテストを含む可能性あり
   cd ..
   ```

   フロントエンドの送信停止とサインアップCookie維持も確認する。

   ```bash
   pnpm --filter @multica/core test -- analytics/index.test.ts ai-traffic/index.test.ts platform/auth-initializer.test.tsx
   ```

5. **必ず変更済みソースからバックエンドとフロントエンドをビルドする**。公式の`make selfhost`で配布済みGHCRイメージをpullしただけでは変更は含まれない。

   ```bash
   make selfhost-build
   ```

   このターゲットが使うDocker Compose構成・イメージタグ・実際に動作するコンテナを確認し、本番ではイメージdigestの固定も検討する。

6. 起動後、サーバーとWeb/デスクトップクライアントの送信遮断を検証する。ネットワーク出口のログ（Firewall, DNS, Proxyなど）で**`telemetry.multica.ai`やPostHog宛の通信が発生しないこと**を確認する。ユーザーが追加したSDKや連携機能の通信までは止めない。必要なら許可リスト方式のegress制御を採用する。

## 追加の防御（設定値）

変更済みソースでは、次の環境変数で分析送信を再有効化できない。これらは上流版との互換用に残している。

```dotenv
DO_NOT_TRACK=true
ANALYTICS_DISABLED=true
POSTHOG_API_KEY=
```

上流版へ戻すと設定の意味が変わる。`DO_NOT_TRACK`と`ANALYTICS_DISABLED`は上流で**独立**している。今後upgradeする場合は、スクリプトのプレビューとテストを再実施する。

## スコープの限界

- **外向き通信を一切なくす変更ではない**。Gitリモート、モデル提供元、メール送信、ユーザーが有効化した連携等は依然として外部へ通信する。
- ログやローカルDB上の既存イベント情報をすべて削除するものではない。
- `server/internal/analytics`のEvent型など、他機能が参照する契約インターフェースは維持する。
- このスクリプトが把握する`posthog-js`およびAI訪問のPostHog送信は停止する。任意のGoogle Analytics、他の独立SDKやアドオン経由の送信までは停止しない。必要ならビルド成果物と実ネットワーク通信を別途監査する。
- 上流変更によりスクリプトが失敗する場合は、コードを強制置換せず新しいコードを再レビューする。

## 確認した主な公式ソース

- [Multicaサーバー起動箇所](https://github.com/multica-ai/multica/blob/main/server/cmd/server/main.go)
- [Multica第一者テレメトリーWorker](https://github.com/multica-ai/multica/blob/main/server/internal/selfhosttelemetry/worker.go)
- [PostHogクライアント生成](https://github.com/multica-ai/multica/blob/main/server/internal/analytics/client.go)
- [PostHog HTTP sender](https://github.com/multica-ai/multica/blob/main/server/internal/analytics/posthog.go)
- [セルフホストテレメトリー仕様](https://github.com/multica-ai/multica/blob/main/SELF_HOSTING.md)
