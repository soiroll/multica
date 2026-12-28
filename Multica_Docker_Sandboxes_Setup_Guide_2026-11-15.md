# Multica × Docker Sandboxes 導入・セットアップ手順書

> **版**: 1.2 / 2026-11-18  
> **対応**: Windows 11 x64 / macOS Apple Silicon、Docker Sandboxes local、Multica v0.9.0  
> **目標**: ブラウザWeb UI → 自己ホストServer → Mountless microVM内daemon/Codex → VCS checkout → Gitブランチ/PR → Web UI確認  
> **関連設計**: `Multica_Docker_Sandboxes_Architecture_2026-11-15.md`  
> **重要**: これは公開資料に基づく実行手順案です。筆者はMulticaとDocker Sandboxesの実機接続試験を完了していません。特にCodexのOAuthプロキシ・VMブート時のdaemon再起動は必ず検証してください。

## 0. セットアップの見取り図

| 段階 | 操作する場所 | 作業 | 終了判定 |
|---|---|---|---|
| 1 | Multica Serverホスト | Docker Compose起動 | Web/API/PostgreSQLが正常 |
| 2 | Serverホスト | HTTPS・DNS・メール認証、セキュリティ設定 | Web UIでWorkspace作成 |
| 3 | Server/VCS | Git連携・Webhook・リポジトリ | Gitリモートを参照できる |
| 4 | Windows/Macホスト | `sbx`導入・ポリシー・認証 | `sbx login`成功 |
| 5 | Windows/Macホスト | Mountless Sandbox生成 | `sbx exec`でLinuxシェルに入れる |
| 6 | microVM内部 | Multica CLI導入・PATログイン | `multica auth status`成功 |
| 7 | microVM内部 | Codex認証確認・daemon起動 | MulticaのRuntimeがオンライン |
| 8 | Web UI + VCS | Git Checkout → タスク実行 → PR/MR | レビュー可能なGit成果物が存在 |
| 9 | ホスト + VM | 再起動と復旧の試験 | Runtimeが再接続可能 |

### Mac miniをServer、Windowsを追加Runnerにする場合

Multica ServerとPostgreSQLはMac miniに1組だけ配置する。WindowsはWeb UIの利用端末とDocker Sandbox実行ホストを兼ね、Windows Sandbox内のdaemonを同じServerへ登録する。WindowsにServerや別の`.env`は用意しない。Mac miniでもタスクを実行する場合は、Mac側Sandboxを別のRuntimeとして登録する。

タスク・実行履歴はMac mini上のServer/DBが管理する。Gitリモートが共有するのはpush済みのブランチやcommitであり、各VM内の未push変更やVMの実行状態は別管理となる。

### WindowsをServer、Macを利用・実行ホストにする場合

Server/PostgreSQLとDocker ComposeはWindowsホストに1組だけ置き、CaddyもWindows上で動かす。MacのブラウザとMac Sandbox内daemonは、Windows Serverと同じWeb/APIのHTTPS名へ接続する。Windowsの`.env`をMacへコピーせず、Macに別Serverを起動しない。Windows Serverの停止中はMacからWeb UI/APIを利用できない。

**先に決めるプレースホルダー（実値に置換）**

```text
WEB_URL=https://multica.example.com
API_URL=https://api.multica.example.com
VCS_URL=https://git.example.com
REPO_URL=https://git.example.com/team/project.git
SANDBOX=sbx-codex-01
DAEMON_ID=sbx-codex-01
```

`example.com`は説明用です。ネットワークポリシー、Multicaの`app_url`/`server_url`、Webhookに同じ値を使ってください。

## 1. Multica Serverの導入（Control Plane）

### 1.1 置き場所を選ぶ

- **本運用推奨**: 常時稼働する管理対象Linuxサーバー/NAS/VMで、Docker ComposeによりMultica Web/API/PostgreSQLを実行する。Windows/macOSのホストはAI実行専用とする。
- **簡易PoC**: Windows/macOSのDocker ComposeにServerを起動してもよい。ただしVMの`localhost`からServerの`127.0.0.1`にはアクセスできない。VM・他ホストに到達可能なTLS入口が必要。
- **Mac miniをServer、Windowsを実行ホストにする構成**: Server/PostgreSQLはMac miniに1組だけ置き、Windowsは同じHTTPS APIへ接続するExecution Planeとして追加する。Mac miniが常時稼働し、WindowsホストとSandbox VMの両方からDNS・TLSで到達できることが前提。本運用でControl Planeと実行ホストを分離する場合は、管理対象Linuxサーバーを推奨する。
- **WindowsをServer、Macを利用・実行ホストにする構成**: WindowsでDocker ComposeとCaddyを動かし、MacのブラウザとSandboxから同じDNS名へ接続する。Windowsファイアウォールで必要なHTTPS受信を許可し、MacとSandboxの双方で名前解決・TLS検証を確認する。
- **WSL2をServerホストにする場合**: 可能だが、既定のNATではWSL内サービスをLAN上のMacからそのまま利用できない。Windows 11 22H2以降のmirrored networkingとHyper-V Firewallの受信許可などが必要になる。WSL内Composeの公開ポートをCaddyから見られることも個別に確認する。ネットワーク構成を簡単に保つなら、Windows ServerではWindowsネイティブのComposeとCaddyを使う。
- CaddyはDocker Composeの公開ポート`127.0.0.1:3000/8080`へ接続できる場所で実行する。Linux ServerならLinux、macOS ServerならmacOS、WindowsネイティブServerならWindowsが基本。WSL2やDocker Desktopを組み合わせる場合は、Caddyを起動するOSから`http://127.0.0.1:8080/readyz`と`http://127.0.0.1:3000`を確認してから進む。
- VCSは既存のGitHub/GitLab/Forgejo/Giteaを利用できる。物理的にMulticaと同居させなくてよい。

### 1.2 前提条件

Serverホストに以下を準備:

- Docker EngineまたはDocker Desktop + **Compose v2**
- Git、テキストエディタ。以下のLinux/macOS例では`openssl`とシェルを使用
- Web/APIに対して到達可能なDNSとTLS証明書・リバースプロキシ
- メール認証用SMTPまたはResend（本番）。PoCのみbackendログから確認コードを読む方式も可
- インターネットアクセス、またはGHCRイメージが取得できる内部レジストリ

共通の確認:

```bash
docker info
docker compose version
```

### 1.3 Serverのファイルを取得・バージョン固定

**Linux/macOSホストの例**:

```bash
# 公開リリースのソース/composeを使用。後でレビューできる固定タグを指定
git clone --branch v0.9.0 --depth 1 https://github.com/multica-ai/multica.git
cd multica

cp .env.example .env
chmod 600 .env
```

WindowsネイティブにServerを置き、公開済みイメージを使う場合は、ソース取得と`.env`編集をPowerShellで行い、Docker ComposeはDocker Desktopから実行する。`make selfhost-build`を使う場合は、ソースをWSL2のLinuxファイルシステム上にcloneし、WSL2からMake/Git/Bashを実行してDocker DesktopのWSL統合を利用する。ビルド元のcheckoutは、配備するMulticaのタグに固定する。

```powershell
git clone --branch v0.9.0 --depth 1 https://github.com/multica-ai/multica.git
Set-Location multica
Copy-Item .env.example .env
```

2026-11-15の調査時点で、GitHub Releasesの最新はv0.9.0（11月13日公開）。更新時は**リリースタグ・backend/frontendのイメージタグ・CLI版**の整合性を再検証してください。GHCRにそのバージョンのイメージが未公開なら、同じタグからのビルドに切り替えます。

### 1.4 `.env`の値を設定

まず**実際に必要な秘密値を2つ生成**します（例はLinux/macOS）。出力値を安全に保管し、リポジトリへコミットしないでください。

```bash
openssl rand -hex 32      # JWT_SECRET 用
openssl rand -base64 32   # MULTICA_VCS_SECRET_KEY 用
```

Windows PowerShellでは次の方法でも別々の乱数値を生成できます。出力を`.env`の対応するキーへ貼り付けます。

```powershell
$rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
$jwtBytes = New-Object byte[] 32
$rng.GetBytes($jwtBytes)
$jwt = -join ($jwtBytes | ForEach-Object { $_.ToString('x2') })
$vcsBytes = New-Object byte[] 32
$rng.GetBytes($vcsBytes)
$vcsKey = [Convert]::ToBase64String($vcsBytes)
$rng.Dispose()
$jwt
$vcsKey
```

`.env`の既存行を編集（**同じキーの重複追加を避ける**）。

```dotenv
# 固定バージョン
MULTICA_IMAGE_TAG=v0.9.0
APP_ENV=production

# セキュリティ上必須：実際に生成した値を入力
JWT_SECRET=<openssl rand -hex 32 の結果>
MULTICA_VCS_SECRET_KEY=<openssl rand -base64 32 の結果>

# ブラウザが使うWebのURL（Windows/Macのどちらから開いても同じ）
FRONTEND_ORIGIN=https://multica.example.com
MULTICA_APP_URL=https://multica.example.com
# daemonが接続するAPI URL。実際のDNS名と証明書を使う
MULTICA_DAEMON_SERVER_URL=https://api.multica.example.com

# Web UIと同じOriginからブラウザ通信する構成
CORS_ALLOWED_ORIGINS=https://multica.example.com

# Webhook送信元のVCSからAPIへ到達できる場合だけ設定する
# MULTICA_PUBLIC_URL=https://api.multica.example.com

# セルフホストGit連携（Compose既定でも有効）
MULTICA_VCS_INTEGRATION_ENABLED=true

# 不要なデプロイ統計の送信を止めたい場合
DO_NOT_TRACK=true

# 本番メール認証：SMTPかResendのどちらかを別途設定
# SMTP_HOST=...
# SMTP_PORT=587
# SMTP_USERNAME=...
# SMTP_PASSWORD=...
# SMTP_FROM_EMAIL=...
# SMTP_TLS=starttls
```

**重要**:
- 上記は`.env`への**編集例**であり、秘密値を`<...>`のまま設定しない。
- `JWT_SECRET`と`MULTICA_VCS_SECRET_KEY`は別用途・別のキー。
- `.env`がGit管理外であることを確認し、`docker compose config`等の出力に秘密が含まれる可能性があるため、診断ログを外部共有しない。
- `DO_NOT_TRACK`はMulticaのファーストパーティー匿名テレメトリ用。`ANALYTICS_DISABLED`とは別。
- **メール未設定の本番運用は避ける**。PoC限定でログに出るコードを使用。
- Composeには`127.0.0.1`バインドが用意される。**`0.0.0.0`へ変更せず**リバースプロキシでTLS公開する。
- この`.env`はServerホストだけに置く。Mac ServerならMac、Windows ServerならWindows側のServer作業ディレクトリに置き、Runnerへコピーしない。
- `FRONTEND_ORIGIN`と`MULTICA_APP_URL`は、利用者がブラウザで開くWeb UIのOriginにする。ブラウザがMacかWindowsかでは変わらない。
- `MULTICA_DAEMON_SERVER_URL`はSandbox内daemonが接続できるAPI URLにする。`localhost`やCompose内部名は指定しない。
- `MULTICA_PUBLIC_URL`はWebhook送信元のVCSからAPIに到達できるURL。Webhookを使わない、またはVCSから到達できるURLがないLAN専用環境では空欄にし、daemon用URLを`MULTICA_DAEMON_SERVER_URL`に明示する。SaaS VCSからWebhookを受けるには、VCSからAPIへの公開経路が別途必要。
- 同じ`https://multica.example.com`からWeb UIを使うなら、`CORS_ALLOWED_ORIGINS`にはそのOriginを一度だけ指定する。WindowsやMacの端末名は追加しない。未設定時は開発用localhost Originが既定なので、ブラウザからBackendへ直接接続するWebSocketやcross-origin API呼び出しが拒否されることがある。

### 1.5 コンテナ起動・健全性確認

Serverホストで:

```bash
docker compose -f docker-compose.selfhost.yml config --quiet
docker compose -f docker-compose.selfhost.yml pull
docker compose -f docker-compose.selfhost.yml up -d
docker compose -f docker-compose.selfhost.yml ps

# Serverホスト上でローカルAPIを検証
curl -fsS http://127.0.0.1:8080/readyz
```

正常例:

```json
{"status":"ok","checks":{"db":"ok","migrations":"ok"}}
```

`postgres=healthy`、`backend`と`frontend`がrunningであること。リリースタグのイメージが存在しない場合、バージョンを勝手に混ぜず、公式SELF_HOSTING.mdの`make selfhost-build`を**同じソースタグ**で利用する。これはServerホスト上でMulticaイメージを作る手順であり、Runnerでは実行しない。WindowsネイティブのServerではWSL2からDocker DesktopのEngineを使ってビルドできる。

`make selfhost-build`はMulticaのBackend/Frontendイメージを現在のcheckoutからbuildして起動する。`make selfhost`は公開済みのリリースイメージをpullして起動する。どちらを選んでも`.env`、Caddy、DNS/TLS、Firewall、メール認証の設定は同じで、`make selfhost-build`がHTTPS入口を構成するわけではない。

### 1.6 HTTPS入口を構成する（Caddy設定例）

**重要：Web UIのブラウザ通信は同一オリジンに限定**する。`multica.example.com`への通常のブラウザ要求はNext.js Frontendへ送信し、**ブラウザ用WebSocket `/ws`だけBackendへ直接転送**する。`api.multica.example.com`はMultica daemon・CLI・VCS Webhook用のBackend入口とする。Multica公式の2ドメイン構成に準拠。これならCookieを別ドメイン間で共有しないため`COOKIE_DOMAIN`設定は通常不要。独自のブラウザAPI直アクセス構成は採用しない。

**CaddyはServerのCompose公開ポートへ到達できるホストOS上で実行します。** 以下のCaddyfileはLinux/macOS/Windows共通です。CaddyとComposeの公開ポートが別々のネットワーク境界にある場合は、`127.0.0.1`が同じ場所を指さないため、そのままでは接続できません。

```text
利用者ブラウザ ── https://multica.example.com ──> Caddy ──> frontend :3000
Sandbox daemon ── https://api.multica.example.com ──> Caddy ──> backend :8080
```

先にDNS名と証明書方式を決めます。

- **公開DNS名＋公開CA**: A/AAAAレコードをCaddyホストへ向ける。通常のACME HTTP/TLS-ALPN検証では、インターネットから80/443へ到達できる必要がある。LAN内だけで使う場合も、DNSがWindows/Mac/Sandbox内でServerへ解決され、経路が到達可能か確認する。外部VCSからWebhookを受けるなら、そのVCSからAPIへ到達できる公開経路も必要。
- **LAN専用**: ルーターにDNS機能がなくても、各クライアントのhostsファイルへ同じ名前とServerの固定IP（DHCP予約など）を登録する方法でPoCできる。ただしSandbox VMはホストのhosts設定を自動継承しないので、VM内でも名前解決を設定・確認する。Caddyの内部CAを使う場合は、そのルート証明書をMac、Windows、Sandbox VMの各信頼ストアへ入れる。TLS検証を無効にしない。

Caddyが公開CA証明書を自動取得するにはDNSと到達可能性の条件を満たす必要があります。LAN専用で外部ポートを開けない場合は、DNSプロバイダー対応CaddyビルドによるDNS-01検証か内部CAを選びます。DNS-01はDNSプロバイダーのAPI資格情報と対応プラグインが必要です。

#### 1.6.1 Linux Server

Ubuntu/WSL2 UbuntuではCaddyの公式Debian/Ubuntu package repositoryを登録して導入します。パッケージはsystemdサービスも設定します。

```bash
sudo apt install --yes debian-keyring debian-archive-keyring apt-transport-https curl
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/gpg.key' | sudo gpg --dearmor -o /usr/share/keyrings/caddy-stable-archive-keyring.gpg
curl -1sLf 'https://dl.cloudsmith.io/public/caddy/stable/debian.deb.txt' | sudo tee /etc/apt/sources.list.d/caddy-stable.list
sudo chmod o+r /usr/share/keyrings/caddy-stable-archive-keyring.gpg
sudo chmod o+r /etc/apt/sources.list.d/caddy-stable.list
sudo apt update
sudo apt install caddy
```

実際のDNS設定後、`/etc/caddy/Caddyfile`へ共通Caddy設定を置きます。

```caddyfile
multica.example.com {
    # Web UIのリアルタイム通信。Next.jsはWS upgradeを代理しない
    @ws path /ws /ws/*
    handle @ws {
        reverse_proxy 127.0.0.1:8080 {
            flush_interval -1
        }
    }

    # Webページ・ログイン・通常API：Next.jsがAPIへ中継する
    handle {
        reverse_proxy 127.0.0.1:3000
    }
}

api.multica.example.com {
    # Multica CLI/daemon接続、/api/daemon/ws、Webhooks
    reverse_proxy 127.0.0.1:8080 {
        flush_interval -1
    }
}
```

Linuxでの`Caddyfile`反映:

```bash
sudo caddy validate --config /etc/caddy/Caddyfile
sudo systemctl reload caddy

# .env更新をComposeに反映する。docker compose restartだけでは再読込されない
docker compose -f docker-compose.selfhost.yml up -d

# Backend、Frontendに対する実際の外部経路を検査
curl -fsS https://api.multica.example.com/readyz
curl -fsS https://api.multica.example.com/health
curl -fsS https://multica.example.com/api/config | grep -o '"daemon_server_url":"[^"]*"'
```

最後の出力が`https://api.multica.example.com`を示すこと。`localhost`を返すなら`.env`の`FRONTEND_ORIGIN`・`MULTICA_APP_URL`・`MULTICA_DAEMON_SERVER_URL`を見直す。出力が空ならAPI設定取得/ルーティングを診断する。**`NEXT_PUBLIC_API_URL`を手動で別オリジンに強制しない**。`/ws`のproxy漏れはブラウザのライブ更新失敗、`/api/daemon/ws`のproxy漏れはdaemonのpollingフォールバック原因となる。

- ServerがLAN内のみで、VMがDocker Sandboxes内部ネットワークの場合、両者からDNS・TCP 443・信頼済み証明書へ到達できる必要がある。
- VCSが外部SaaSならWebhookの到達経路（公開TLS、VPN、リバーストンネル等）を別途検証する。**TLS検証は無効化しない**。
- `127.0.0.1:3000/8080`はServerホスト上のCompose公開先であり、microVMの`localhost`ではない。

#### 1.6.2 macOS Server

ServerとComposeをmacOS上で動かす場合、MacのターミナルでCaddyを導入し、上記と同じCaddyfileを`$(brew --prefix)/etc/Caddyfile`に置きます。CaddyのHomebrew formulaは`brew services`で起動できます。

```bash
brew install caddy
mkdir -p "$(brew --prefix)/etc"
caddy validate --config "$(brew --prefix)/etc/Caddyfile" --adapter caddyfile
```

Caddyが80/443をlistenできる権限で起動してください。権限を持たないユーザーサービスでは特権ポートをbindできない場合があります。前景起動での確認は次のとおりです（終了するまでターミナルを占有します）。

```bash
sudo "$(brew --prefix)/bin/caddy" run --config "$(brew --prefix)/etc/Caddyfile" --adapter caddyfile
```

前景起動を確認したら`Ctrl+C`で停止してからサービスを登録します。

常時稼働させる場合は、macOSの起動時サービスとしてCaddyを登録し、root権限・自動起動・証明書データの永続化を確認します。Homebrew formulaのサービスは`brew services`で起動できますが、80/443を使うにはrootサービスとして登録する必要があります。Homebrewサービスをrootで管理する方法を採る場合は、root実行の影響を理解したうえで使ってください。

```bash
sudo "$(brew --prefix)/bin/brew" services start caddy
sudo "$(brew --prefix)/bin/brew" services list
```

手軽さと再起動時の確実性を優先する本運用ではLinux Serverを推奨します。

#### 1.6.3 Windows Server、Macから接続

この構成ではWindowsネイティブのDocker Desktop/ComposeとCaddyを使い、Mac側は利用者ブラウザと任意のSandbox Runnerとして接続します。Caddyfileは上記と同じ内容で、WindowsのCaddyから`127.0.0.1:3000/8080`へ代理します。

1. **Windows ServerのComposeを確認**（PowerShell）:

   ```powershell
   docker compose -f docker-compose.selfhost.yml ps
   curl.exe -fsS http://127.0.0.1:8080/readyz
   ```

   Windowsホスト上で`readyz`が正常応答し、`127.0.0.1:3000`のFrontendも応答することを確認します。

2. **CaddyをWindowsへ導入**:

   Caddy公式インストール資料にあるWindows向け配布方法（公式バイナリ、Chocolatey、Scoopなど）から導入します。Chocolatey/Scoopはコミュニティ管理の配布経路です。`caddy.exe`を`C:\caddy\caddy.exe`に配置し、`C:\caddy\Caddyfile`に前節の共通設定を書きます。

   ```powershell
   New-Item -ItemType Directory -Force C:\caddy | Out-Null
   & C:\caddy\caddy.exe validate --config C:\caddy\Caddyfile --adapter caddyfile
   & C:\caddy\caddy.exe run --config C:\caddy\Caddyfile --adapter caddyfile
   ```

   まず管理者PowerShellで前景起動して確認します。確認後は`Ctrl+C`で停止してから、以下の例でWindowsサービスとして登録し、自動起動を設定します。パスや起動引数を変えた場合は`binPath`を合わせてください。

   ```powershell
   sc.exe create caddy start= auto binPath= "C:\caddy\caddy.exe run --config C:\caddy\Caddyfile --adapter caddyfile"
   sc.exe start caddy
   ```

   Caddyfileを変更した後は管理者PowerShellから反映します:

   ```powershell
   & C:\caddy\caddy.exe reload --config C:\caddy\Caddyfile --adapter caddyfile
   ```

3. **Windows FirewallでHTTPS受信を許可**:

   LAN内限定の例です。管理者PowerShellで実行し、ネットワークプロファイルがPrivateであることを確認してください。

   ```powershell
   New-NetFirewallRule -DisplayName "Multica Caddy HTTPS (LAN)" `
     -Direction Inbound -Action Allow -Protocol TCP -LocalPort 443 `
     -RemoteAddress LocalSubnet -Profile Private
   ```

   HTTP→HTTPSリダイレクトやACME HTTP-01検証に80/TCPを使う場合は、80番の受信規則も必要です。インターネット公開時は、ルーターの転送・Firewallの送信元範囲・公開リスクを別途設計してください。LAN内接続だけなら、Dockerの3000/8080番をLANへ公開する必要はありません。

4. **Windows Serverの名前をMacとSandboxから引けるようにする**:

   DNSサーバーを使わないPoCでは、Windows Serverの固定/予約IPを使い、Windows Serverのhosts（`%SystemRoot%\System32\drivers\etc\hosts`）とMacの`/etc/hosts`へ次の形式で追加します。Sandbox VMのhostsには別途登録が必要です。

   ```text
   192.168.1.50 multica.example.com api.multica.example.com
   ```

   `192.168.1.50`はWindows Serverの実IPへ置き換えます。名前は`.env`、ブラウザ、Caddyfileのサイト名、daemon設定のすべてで一致させます。Sandbox内から名前解決できなければ、端末側hostsだけでは不十分です。LAN DNSを用意するか、Sandbox内にも同じ名前解決設定を行います。hostsファイル編集後はMac・Windows双方で名前解決を確認してください。

   LAN DNSがなくPoCとしてVMに直接登録する場合は、Sandbox内で次を実行します（VMを作り直したら再設定が必要です）:

   ```bash
   echo "192.168.1.50 multica.example.com api.multica.example.com" | sudo tee -a /etc/hosts
   ```

   LAN専用で公開CAの検証を使えない場合は、Caddyfileの**両方のsite block**に`tls internal`を追加します。Caddyのデータディレクトリにある`pki/authorities/local/root.crt`をMac、Windows、Sandbox VMへ安全に配布して信頼させます。配布するのは公開ルート証明書だけで、CAの秘密鍵はコピーしません。

5. **MacからWeb/APIとTLSを確認**:

   ```bash
   dscacheutil -q host -a name api.multica.example.com
   curl -fsS https://api.multica.example.com/readyz
   ```

   内部CAを使う場合は、Macのシステム/ブラウザとSandbox VMの双方にCaddyのルートCA証明書を信頼させてから確認します。続けてMacブラウザで`https://multica.example.com`を開き、ログインできることを確認します。

6. **Mac SandboxをRunnerにする場合はVM内からも確認**:

   Macで作ったSandbox VM内から`curl -fsS https://api.multica.example.com/readyz`を実行します。成功した後に、[4.2節](#42-multica-serverへ接続する)でWindows ServerのAPI URLを指定し、daemonを登録します。macOSホストのhosts設定だけではVM内の名前解決やCaddyのCA信頼は完了しません。

#### 1.6.4 WSL2をServerにする場合

WSL2 Ubuntu内でServer/ComposeとCaddyを動かすこと自体は可能です。ただし、WSL2の既定NATではWindowsからWSLへのlocalhost転送が主な前提で、LAN上のMacからWSLへ直接接続できる構成とは限りません。Macから到達させるにはWindows 11 22H2以降でmirrored networkingを有効にし、Hyper-V Firewallの受信規則を設定します。

Windowsの`%UserProfile%\.wslconfig`に次を設定してから、PowerShellでWSLを停止・再起動します:

```ini
[wsl2]
networkingMode=mirrored
firewall=true
```

```powershell
wsl --shutdown
```

管理者PowerShellでWSLへの443/TCP受信を許可する例:

```powershell
New-NetFirewallHyperVRule -Name "MulticaCaddyHTTPS" `
  -DisplayName "Multica Caddy HTTPS" -Direction Inbound `
  -Protocol TCP -LocalPorts 443 -Action Allow `
  -VMCreatorId '{40E0AC32-46A5-438A-A0B2-2B479E8F2E90}'
```

80/TCPもHTTPリダイレクトまたはACME HTTP-01に使う場合は、別のHyper-V受信規則を追加します。LAN上のMacからはWSLのNAT IPではなくWindowsのLAN側IPへ名前を解決し、Caddyが到達可能であることを確認します。Docker DesktopのCompose公開ポートをWSL内Caddyが`127.0.0.1`で見られることも先に確認してください。

WSL2を採用する場合は、[MicrosoftのWSLネットワーク手順](https://learn.microsoft.com/en-us/windows/wsl/networking)に従い、`api.multica.example.com`をWSL Serverへ到達させた状態で、Windowsホスト・Mac・Sandbox VMの3か所からDNS、TCP 443、証明書検証、`/readyz`をテストしてください。既定NATのまま、Windowsのlocalhost転送だけでMacから接続できるとは見なさないでください。運用を単純にしたい場合、Windows ServerではCaddyもComposeもWindowsネイティブで動かす構成を選びます。

### 1.7 Web UIで初期アカウント・Workspace作成

1. ブラウザで`https://multica.example.com`へアクセス。
2. 管理者ユーザーでサインインし、Workspaceを作成。
3. PoCでメール未設定の場合のみ、Serverホストで`docker compose -f docker-compose.selfhost.yml logs backend`を調べて確認コードを読み取る（ログは機密として扱う）。
4. 初期登録後に公開サインアップ/Workspace作成権限を制限する。`ALLOW_SIGNUP`、`DISABLE_WORKSPACE_CREATION`、`WORKSPACE_CREATION_ALLOWED_EMAILS`の公式設定を確認して適用。
5. **daemon専用のMulticaユーザー**を準備し、必要なWorkspaceだけに所属させる。個人の管理者PATをVMへ持ち込まない。

### 1.8 Server→VCSの連携

**Forgejo/Gitea/GitLabの例**:

1. Gitホスティングで、Multica Server用のAPIアクセストークンを作成（公式要求に従う最小権限）。
2. Web UIの`設定 → コード`からセルフホストGitを選択してVCS URL、トークンを設定。
3. Multicaが発行したWebhook URLとsecretをコピー（secretは一度しか表示されない）。
4. VCSのRepo/Organization側のWebhookに**POST + JSON + secret**を登録し、PR/MRとCIイベントを選択。
5. テストWebhookを送信し、Multica Serverへ届くことを確認。

**GitHubの場合**は公式GitHub連携の方式を使用。Server側のVCSトークンは**PR/CI監視とリンク**用であり、VMからのGit clone/pushに必要な資格情報とは区別する。

## 2. Windows 11 / macOSにDocker Sandboxesを導入（Execution Plane）

### 2.1 Windows 11（管理者PowerShell）

```powershell
# 初回のみ：ローカルSandbox用のハイパーバイザー機能を有効化
Enable-WindowsOptionalFeature -Online -FeatureName HypervisorPlatform -All
```

変更後に要求された場合はWindowsを再起動。通常権限のPowerShellで:

```powershell
winget install -h Docker.sbx
sbx version
sbx login
```

Docker公式では**`sbx`にDocker Desktop/Engineのインストールは必須ではない**。Serverを同じWindowsマシンでDocker Compose起動する場合のみ、別途Docker Desktop/Engineが必要。

Mac mini上の既存ServerへWindowsを追加する場合、Windowsでは上記の`sbx`導入だけを行い、Server/Composeは起動しない。Windows用Sandboxとdaemon IDはMac側と分ける（例: `sbx-codex-win-01`）。具体的な接続確認と登録手順は[2.5節](#25-mac-mini上のserverへwindows-runnerを追加)を参照。

### 2.2 macOS（Apple Silicon）

```bash
brew trust docker/tap
brew install docker/tap/sbx
sbx version
sbx login
```

ローカルSandbox対応要件はApple Silicon・macOS 14以降。Intel MacでのローカルSandboxは対象外。

### 2.3 共通セキュリティ初期化（両OS）

```bash
# 既存のルールを確認
sbx policy ls

# 初回のネットワークポリシー（PoC用）。既にポリシーがあるなら再初期化せず評価する
sbx policy init balanced

# 個人SSH Agentの代理利用を禁止
sbx settings set ssh.agentForwardingEnabled false
sbx daemon restart

# 実際の値を確認
sbx settings get ssh.agentForwardingEnabled
```

- `balanced`は**診断しやすい初期PoC用**。本番での全面許可ではないが、最小宛先許可にもならない。
- 本運用に移る前に`sbx policy init deny-all`と許可ルール、または**既存ポリシーのレビュー済み再構成**で絞る（`sbx policy init`は既存構成に再実行しない）。
- `sbx settings set`はホストのSandboxes全体に影響し得るため、既存利用環境では管理者へ確認。
- `--skills=off`は個別VMの作成時に指定。

本運用ポリシーの**例（新規インストールで初期化前に選択する場合のみ）**:

```bash
sbx policy init deny-all
sbx policy allow network api.multica.example.com:443
sbx policy allow network git.example.com:443
sbx policy allow network github.com:443
sbx policy allow network api.openai.com:443
sbx policy ls
```

上記だけではGitHub配布アセットやOAuth関連ドメインが不足する可能性がある。実際のセットアップ・動作ログを確認して必要な配布先、プロバイダーの認証先、パッケージレジストリを**個別追加**する。SSH方式のGitを使う場合はVCSの22/TCPも必要。

### 2.4 Codexのモデル認証をホストで設定

```bash
sbx secret set openai --oauth
```

OAuth認証はホストブラウザで完了し、macOS Keychain/Windows Credential Manager等のホスト側保存先を使用。Docker公式は標準のCodex Sandbox起動時にこの認証をサポートする。

**要検証**: Multica経由のCodex起動は`codex app-server`。ホストOAuthプロキシを引き継いでモデルに接続できるかは実機で判定する。認証できないのに「隔離認証が実現した」と判断しない。

### 2.5 Mac mini上のServerへWindows Runnerを追加

この節は、Mac mini上でServer/PostgreSQLが稼働し、DNS名・TLS証明書・リバースプロキシを設定済みの環境向け。Windows側にServerや`.env`は作らない。Mac側Sandboxも使う場合は、後述のdaemon識別子をMac用とWindows用で分ける。

1. **WindowsホストからAPIのDNS・TLS・HTTPSを確認**（PowerShell）:

   ```powershell
   Resolve-DnsName api.multica.example.com
   Test-NetConnection api.multica.example.com -Port 443
   Invoke-RestMethod https://api.multica.example.com/readyz
   ```

   `readyz`が正常応答し、証明書検証に成功すること。ブラウザから`https://multica.example.com`へログインできることも確認する。Windowsホストの確認だけではSandbox VM内の到達性を証明しないため、次のVM内テストも行う。

2. **WindowsホストのSandboxネットワークポリシーを確認**:

   ```powershell
   sbx policy ls
   ```

   既存ポリシーを確認し、SandboxからAPI、VCS、モデル認証/API、必要な配布先へ接続できるルールを用意する。既存構成に`sbx policy init`を再実行しない。最小許可ルールの例は[2.3節](#23-共通セキュリティ初期化両os)を参照する。Windowsホストへ受信ポートを開ける必要はなく、SandboxからServerへの外向きHTTPS/WebSocket接続を使う。

3. **Windowsホストで別名のMountless Sandboxを作成**（PowerShell）:

   ```powershell
   sbx create --name sbx-codex-win-01 --skills=off --cpus 4 --memory 8g codex
   sbx ls
   sbx exec -it sbx-codex-win-01 bash
   ```

   ホスト作業ディレクトリをマウントしない。VM内で次を確認する:

   ```bash
   uname -m       # Windows 11 x64では通常 x86_64
   curl -fsS https://api.multica.example.com/readyz
   ```

   API到達・TLS検証に失敗した場合、daemon登録へ進まずDNS、証明書信頼、Sandboxネットワークポリシーを修正する。

4. **VM内にCLIを導入して既存Serverへログイン**:

   VM内bashで[3.2節](#32-microvm内の前提ツールとcpuを確認)と[4.1節](#41-固定版アーキテクチャ別アセット)を実行する。続けて[4.2節](#42-multica-serverへ接続する)の`server_url`に`https://api.multica.example.com`、`app_url`に`https://multica.example.com`を設定し、専用実行ユーザーのPATでログインする。ここで指定するURLはMac側Server用`.env`と同じ公開DNS名を使う。PATはVM内に保存され、VM内のAIから読み取り可能になり得るため、必要なWorkspaceだけを許可した専用アカウントを使う。

5. **Windows用の一意なRuntime名でdaemonを登録**（VM内bash）:

   ```bash
   multica daemon start \
     --daemon-id sbx-codex-win-01 \
     --device-name sbx-codex-win-01 \
     --runtime-name "Windows Sandbox Codex 01" \
     --max-concurrent-tasks 1

   multica daemon status
   ```

   Mac側でもdaemonを動かす場合、Mac側の`--daemon-id`、`--device-name`、`--runtime-name`には別の値（例: `sbx-codex-mac-01`）を使う。Server上では各daemonが別Runtimeとして表示される。

6. **Web UIで実行先を割り当てて確認**:

   Runtime一覧で`Windows Sandbox Codex 01`がOnlineであることを確認し、テストAgentのRuntimeに割り当てる。読み取り専用タスクを1件実行し、Windows VM内のdaemonログとMultica実行履歴を確認する。Git成果物の共有確認には、テストRepoへpushしたブランチを使う。別VMの未pushファイルや実行中プロセスが共有されるとは扱わない。

## 3. Mountless microVMを作成（両OSで共通）

### 3.1 Sandbox作成

```bash
# 作業ディレクトリ引数を与えないこと（Mountless）
sbx create --name sbx-codex-01 --skills=off --cpus 4 --memory 8g codex

# 作成状態を確認
sbx ls

# Linux VMシェルへ入る。停止中なら自動起動する
sbx exec -it sbx-codex-01 bash
```

**禁止する指定**: ホストリポジトリのパス、`.`、`--clone`、不必要な`--mount`。

Codex標準テンプレートを使用。後から多CLI・多数VMに展開するとき、Docker Kits（2026-11時点ではEarly Access）でMultica/CLIを含む標準イメージへまとめる。最初からカスタムKitを前提にしない。

### 3.2 VM内の前提ツールとCPUを確認

以下は**microVM内のbash**で実行:

```bash
uname -s
uname -m       # Windows x64ホストはx86_64、Apple Siliconはaarch64を想定
command -v codex
codex --version
command -v git
git --version
command -v curl
```

`git`/`curl`/`ca-certificates`が足りなければ、VM内だけでOSのパッケージ管理機構を使って導入する。ホストにはインストールしない。

## 4. microVM内部にMultica CLIを安全にインストール

### 4.1 固定版・アーキテクチャ別アセット

以下は**VM内bash**で実行。公式リリースの`checksums.txt`とSHA-256照合を行い、配布バイナリだけインストールする（`curl | bash`の直接実行は避ける）。

```bash
set -euo pipefail
VER=0.9.0
case "$(uname -m)" in
  x86_64) ARCH=amd64 ;;
  aarch64|arm64) ARCH=arm64 ;;
  *) echo "未対応CPUアーキテクチャ" >&2; exit 1 ;;
esac
ASSET="multica-cli-${VER}-linux-${ARCH}.tar.gz"
BASE="https://github.com/multica-ai/multica/releases/download/v${VER}"

mkdir -p "$HOME/.local/bin"
WORK=$(mktemp -d)
cd "$WORK"
curl --fail --location --show-error --silent "${BASE}/${ASSET}" --output "$ASSET"
curl --fail --location --show-error --silent "${BASE}/checksums.txt" --output checksums.txt

# checksums.txt内で正しいファイル名が見つかることを確認し、SHA-256を照合
MATCH=$(grep -F " ${ASSET}" checksums.txt || true)
test -n "$MATCH" || { echo "対象のchecksum行がないため中止" >&2; exit 1; }
printf '%s\n' "$MATCH" | sha256sum -c -

tar -xzf "$ASSET" multica
install -m 0755 multica "$HOME/.local/bin/multica"
export PATH="$HOME/.local/bin:$PATH"
multica version
```

**検証上の注意**: Releaseのアーカイブ内に`multica`があることは公式のCLI_INSTALL.mdに基づく。`checksums.txt`の記法が変更された場合は、機械的に検証をすり抜けるよう変更せず、リリースページのSHA-256と直接照合する。シェルを開き直した後も`PATH`に`~/.local/bin`が含まれるように設定する。

※ インストールはVMのファイルシステムだけに反映される。VMを**停止・再起動**しても残るが、**削除**すると消失する。

### 4.2 Multica Serverへ接続する

microVM内のbashで、実環境のTLS公開URLに変更して実行:

```bash
export PATH="$HOME/.local/bin:$PATH"

multica config set server_url https://api.multica.example.com
multica config set app_url https://multica.example.com
multica config set workspaces_root "$HOME/multica_workspaces"

# Web UIの「設定 → API Token」で、専用実行ユーザーのPATを先に作成
# ここでは引数に直接書かず、対話プロンプトに貼り付ける
multica login --token=

multica auth status
```

- **Multica WebブラウザのCookieをVMへコピーしない**。
- PATはVM内の`~/.multica/config.json`等に保存され、daemonが同じPATを使用する。PATは限定された実行トークン`mat_`とは異なり、アカウントのWorkspace/API権限を持つ。
- このVM内のAIがPATへ到達可能な残余リスクがある。**必要なWorkspaceだけの専用アカウント**で発行する。
- 接続不能なら先にAPIのDNS/TLS・`/health`・Sandboxのネットワークポリシーを調べる。

### 4.3 daemon登録・起動

**microVM内部**で:

```bash
export PATH="$HOME/.local/bin:$PATH"
command -v codex
command -v multica

multica daemon start \
  --daemon-id sbx-codex-01 \
  --device-name sbx-codex-01 \
  --runtime-name "Sandbox Codex 01" \
  --max-concurrent-tasks 1

multica daemon status
multica daemon logs -n 100
```

Runtime登録には`codex`が`PATH`上にあることが必要。起動時にRuntime登録されるのはVM自体ではなく、**VM内のdaemon×Codex**。

- `Daemon: running`
- `Agents`に`codex`
- `Workspaces`の対象が1以上
- Server上で該当Runtimeがオンライン

この4点を確認する。CLI未検出ならPATHを修正後、`multica daemon restart`で再検出する。

## 5. Codexモデル認証のE2Eゲート（最重要）

### 5.1 最初のタスクは読み取り専用に限定

1. Multica Web UIで、VMに登録された`Sandbox Codex 01`をAgentのRuntimeに設定する。
2. テスト用の公開または権限を限定したGitリポジトリをプロジェクトリソースに追加する。
3. 「リポジトリのREADMEとディレクトリ構成を調べ、コード変更をせず説明する」と指示する。
4. Multicaの実行ログとVM内の`multica daemon logs`を見て、`codex app-server`の起動・モデル応答を確認する。

**判定**:
- 成功: ホストOAuthプロキシ経由でのMultica→Codex実行が動いた可能性が高い。ただし資格情報ファイルがVM内に残っていないか追加点検する。
- 失敗: Codexの起動・モデルAPI到達性・ネットワーク許可・OAuthプロキシ互換性を区別して診断。`sbx run codex`の成功だけではMultica経由の成功を証明しない。
- 隔離強度の高い本運用へ進む前に、資格情報がVM内で参照可能かを評価する。**追加検証なしにVM内へ個人の認証情報をコピーしない**。

## 6. VCSからコードを取得し、成果物をPR/MRで管理

### 6.1 Web UIでプロジェクト・リポジトリを登録

1. `設定 → コード`でWorkspaceのVCS連携を確認。
2. `プロジェクト → リソース → リポジトリ`で実際のGit URLを登録する。
3. ローカルフォルダリソースは**使用しない**。ブラウザ操作だけで完結するGitリポジトリ方式を選ぶ。
4. ブランチ/ref（必要な場合）を指定する。

公式の「GitHubリポジトリ」というUI名でも、**ランタイムが到達できる任意のGit URLを利用可能**と説明されている。

### 6.2 Git認証をVM専用にする

- **PoC推奨**: 最初は公開Repoをread-onlyでcloneし、Gitモデル/daemonの接続動作を切り分ける。
- プライベートRepo: VM専用の**リポジトリ限定deploy key**、または用途限定のGit credential helperを使用する。ホストの個人SSH Agentは転送しない。
- HTTPS tokenをGit remote URLに埋め込まない（履歴・ログ・`git remote -v`に残る）。
- VM内のAIにsudo権限があればGit鍵も読める可能性があることを前提に最小権限化する。
- 必ず保護ブランチ/PR承認/CIをGitホスティング側で設定し、AIがdefault branchへ直接pushできないようにする。
- GitHub APIを使う場合は、Dockerのホスト側`sbx secret set github`によるプロキシ方式を検討できるが、任意のForgejo/Gitea/GitLabへのGit pushにそのまま使えるとは限らない。

### 6.3 初回の書込みタスク

1. テスト用Repoで、実害のないドキュメント追記を指示する。
2. Agentには新規ブランチの作成、commit、push、PR/MR作成を**承認済みの作業範囲内だけ**実行させる。
3. Gitホストでコミット差分、PR、CIを確認する。
4. Multicaの該当タスクへPR/MRが紐付くか確認する（タスク番号をブランチ名・タイトルなどに含める）。
5. レビューとマージは人間が行う。実装タスクと承認・統合処理を分離する。

## 7. 運用・再起動・停止

### 7.1 日常確認（Windows/macOSホスト）

```bash
sbx ls --format json
sbx exec sbx-codex-01 multica daemon status
```

`sbx exec`は停止中のVMを起動するため、**状態確認がVMを起動する副作用**を持つ点に注意。停止させたままの稼働状況を知りたい場合はまず`sbx ls`を使う。

### 7.2 daemonが停止している場合

```bash
# ホストOSで実行：sbx execがVMを起動して内部コマンドを実行
sbx exec sbx-codex-01 multica daemon start \
  --daemon-id sbx-codex-01 \
  --device-name sbx-codex-01 \
  --runtime-name "Sandbox Codex 01" \
  --max-concurrent-tasks 1

sbx exec sbx-codex-01 multica daemon status
```

**必要条件**: `multica`が`sbx exec`から見えるPATHに存在すること。手順4のユーザーローカルインストールではPATHがインタラクティブシェルだけに限定される可能性がある。その場合は`sbx exec sbx-codex-01 /home/agent/.local/bin/multica ...`のように**VM内の実パスを確認して絶対パスで実行**する（`/home/agent`はVMの`whoami`/`$HOME`で確認し、決めつけない）。

### 7.3 VMの停止

```bash
# タスク・未commit・未push差分を確認してから
sbx stop sbx-codex-01
sbx ls
```

停止後もVMのファイルは保持される。**`sbx rm`はVMファイルシステムを削除するのでPoCの通常停止には使わない**。

### 7.4 自動起動について

`multica daemon autostart enable`はOSのユーザーsystemd/XDG自動起動を登録する機能。しかしDocker SandboxのmicroVMでユーザーsystemdや通常のログインイベントが動作することまでは保証されない。

**初期版では自動起動を前提としない**。ホスト再起動後に:

1. `sbx ls`でVMの状態を確認する。
2. `sbx exec`でVMを起動し、daemon startを実行する。
3. Multica Web UIのRuntimeがオンラインへ戻るまで確認する。

後続のHost Controllerはこれを自動化する。ただしWeb UIのタスク作成フロー自体は従来通りServer→daemonで完結する。

### 7.5 Serverのバックアップ・アップグレード

- PostgreSQLと`backend_uploads`のバックアップを確保する。VCS側のRepoもGitサーバー側で独立にバックアップする。
- イメージのアップグレード前にDBバックアップ。Multicaのmigrationは自動実行で前方向のみ。
- **公式の例（Linux/macOSシェル）**:

```bash
docker compose -f docker-compose.selfhost.yml exec -T postgres \
  pg_dump -U multica multica > multica-backup.sql && gzip multica-backup.sql
```

- PowerShellでは出力リダイレクトの文字コード等の差があるため、同じパイプ・リダイレクトをそのまま移植せず、バイナリ安全なバックアップ方式を別途確認する。
- `docker compose down -v`を**通常運用で実行しない**（DBボリュームを削除する）。
- Multica Server・CLI・Sandbox kitはバージョンを固定し、更新時は段階的に検証する。

## 8. トラブルシュート早見表

| 症状 | 最初に確認する対象 | 原因候補 |
|---|---|---|
| Web UIが開けない | reverse proxy/TLS、frontendコンテナ | DNS、証明書、ポート |
| Multica `/readyz`失敗 | backend、postgres、migration | DB未起動、`.env`不備 |
| VMからServerに接続できない | API DNS、VMネットワークポリシー、TLS | **VMのlocalhost誤指定**、denyルール |
| daemonは起動するがRuntimeなし | `command -v codex`、daemon logs | CLI未検出、PATH問題 |
| RuntimeはOnlineだが実行できない | daemonログ、CLIモデル認証 | `codex app-server`/OAuth Proxyの互換性 |
| Repoをcheckoutできない | Git URL、VM→VCS、認証 | host SSHを使えない、証明書、Git権限 |
| PR/CIがMulticaに表示されない | VCS連携、Webhookシークレット、イベント | Server→VCS API/Webhook到達性 |
| VM再起動後にRuntimeがOffline | `sbx ls`、`multica daemon status` | daemonの自動起動機構が動作していない |
| GitはPush済だがPRがない | CLI権限、GitホストAPI、実行指示 | PR生成は標準で強制されない |
| VM破棄後に成果物消失 | VCSのリモートブランチ | 未commit・未pushだった |

ログにPAT、Gitトークン、Cookie、モデルAPIキーを貼り付けないこと。問題報告では値を完全にマスクする。

## 9. 動作受入チェックリスト

- [ ] Composeのpostgres/backend/frontendが正常
- [ ] HTTPS Web UIとAPI `/readyz`・`/health`が到達可能
- [ ] Web UIからログインでき、必要Workspaceを作成できた
- [ ] ServerのVCS連携とWebhookの疎通を確認
- [ ] Windows/macOSホストで`sbx login`、VM作成、`sbx exec`成功
- [ ] Windows Runnerを使う場合、Windows Sandbox内から同じAPIの`/readyz`へTLS検証付きで到達
- [ ] Mac/Windows双方でdaemonを動かす場合、それぞれ異なるdaemon IDでRuntime登録
- [ ] Web UIでWindows Runtimeを選択し、Windows VM上のdaemonによる読み取り専用タスクが成功
- [ ] VMはMountlessでホストの個人ファイルが見えない
- [ ] ホストSSH Agent転送と共有Skillsを無効化した
- [ ] `codex --version`と`multica version`をVM内で確認
- [ ] `multica auth status`と`multica daemon status`が正常
- [ ] Web UIのAgentに**VM内Runtimeだけ**を設定
- [ ] Codex `app-server`がモデル認証に成功し、ホスト資格情報のVM内露出を点検
- [ ] VM内のGit checkoutからread-onlyタスクが成功
- [ ] テストRepoでブランチPush＋PR/MR作成、CI・レビューまで確認
- [ ] VM停止・再起動後に同じRuntimeが復帰
- [ ] Server/VCSのバックアップとPAT失効手順を用意

## 10. 本番移行を止める条件

次のいずれかが残る間は、個人・本番リポジトリを扱わずPoCに限定してください。

1. **Codex `app-server`経由のホスト側OAuthプロキシ動作が未確認**、かつVMへの資格情報保存リスクを受け入れていない。
2. Multicaの広権限PATが管理者本人のアカウントで発行されている。
3. VCS書込み権限が組織全体または保護ブランチまで及ぶ。
4. Sandboxにホストディレクトリ/個人SSH Agent/不要Skillsが渡されている。
5. ServerのDNS/TLS、Webhook、バックアップが未整備。
6. VM削除前の未push成果物の検査手順がない。

---

## Reference URLs

1. Multica: Self-host quickstart — https://multica.ai/docs/ja/self-host-quickstart
   - Caddy/WSS公式実装例: https://github.com/multica-ai/multica/blob/main/apps/docs/content/docs/self-host-quickstart.mdx
2. Multica: Self Hosting Guide — https://github.com/multica-ai/multica/blob/main/SELF_HOSTING.md
3. Multica: Compose definition — https://github.com/multica-ai/multica/blob/main/docker-compose.selfhost.yml
4. Multica: Environment variables — https://github.com/multica-ai/multica/blob/main/apps/docs/content/docs/environment-variables.mdx
5. Multica: Daemons and runtimes — https://multica.ai/docs/ja/daemon-runtimes
6. Multica: Auth and tokens — https://multica.ai/docs/ja/auth-tokens
7. Multica: VCS integration — https://multica.ai/docs/ja/vcs-integration
8. Multica: Project resources — https://multica.ai/docs/ja/project-resources
9. Multica: CLI and daemon reference — https://github.com/multica-ai/multica/blob/main/CLI_AND_DAEMON.md
10. Multica: CLI Install — https://github.com/multica-ai/multica/blob/main/CLI_INSTALL.md
11. Multica: v0.9.0 release — https://github.com/multica-ai/multica/releases/tag/v0.9.0
12. Docker: Install sbx — https://docs.docker.com/ai/sandboxes/install/
13. Docker: `sbx create` — https://docs.docker.com/reference/cli/sbx/create/
14. Docker: `sbx exec` — https://docs.docker.com/reference/cli/sbx/exec/
15. Docker: `sbx policy init` — https://docs.docker.com/reference/cli/sbx/policy/init/
16. Docker: Credentials — https://docs.docker.com/ai/sandboxes/configuration/credentials/
17. Docker: Codex — https://docs.docker.com/ai/sandboxes/agents/codex/
18. Docker: Default security — https://docs.docker.com/ai/sandboxes/security/defaults/
19. Docker: Git workflows — https://docs.docker.com/ai/sandboxes/workflows/git/
20. Docker: `sbx stop` — https://docs.docker.com/reference/cli/sbx/stop/
21. Caddy: Install — https://caddyserver.com/docs/install
22. Caddy: Keep Caddy Running (Linux/Windows services) — https://caddyserver.com/docs/running
23. Caddy: Automatic HTTPS and ACME challenges — https://caddyserver.com/docs/automatic-https
24. Microsoft: Accessing network applications with WSL — https://learn.microsoft.com/en-us/windows/wsl/networking
25. Microsoft: Windows Firewall command line — https://learn.microsoft.com/en-us/windows/security/operating-system-security/network-security/windows-firewall/configure-with-command-line
26. Microsoft: Hyper-V Firewall — https://learn.microsoft.com/en-us/windows/security/operating-system-security/network-security/windows-firewall/hyper-v-firewall
27. Microsoft: `New-NetFirewallHyperVRule` — https://learn.microsoft.com/en-us/powershell/module/netsecurity/new-netfirewallhypervrule
28. Homebrew: Caddy formula and service — https://formulae.brew.sh/formula/caddy
