# Multica × Docker Sandboxes 共通アーキテクチャ設計書

> **版**: 1.2 / 2026-11-18  
> **対象**: Windows 11 x64、Apple Silicon macOS、Multica v0.9.0（調査時点の最新リリース）  
> **位置付け**: 公式資料・公開ソースに基づく設計案。実機による結合試験は未実施。  
> **導入手順**: `Multica_Docker_Sandboxes_Setup_Guide_2026-11-15.md`

## 0. エグゼクティブサマリー

- **操作画面はブラウザのMultica Web UIのみ**。Multica Desktopは利用しない。
- **Control Plane**: セルフホストのMultica Server（Web/API/PostgreSQL）と、GitホスティングによるVCS。VCSは論理的にControl Planeの一部だが、同じマシンに配置する必要はない。
- **Execution Plane**: Windows/macOSホスト上のDocker Sandboxesによる**Mountless Linux microVM**。VM内に`multica daemon`とAI CLI（初期はCodex）を置く。
- **コードと成果物の正本はGitリモート**。VM内のcheckout/キャッシュは作業コピー。ホスト作業ディレクトリはマウントしない。
- **実行制御はMultica Server ↔ daemon**で完結。Host Controllerはタスクを横取りしない。初期版では導入せず、VM運用自動化が必要になってから追加。
- **PoCは1VM・1CLI・同時実行1件**。タスクごとにVMを使い捨てる方式は後続課題。
- **重要な残余リスク**: VM内部ではAI CLIがsudo権限を持ち得る。`~/.multica/config.json`にある広権限PATやGit資格情報を、VM内のAIが読み取る可能性がある。microVMはホストへの境界であり、**同一VM内の資格情報保護の境界ではない**。

## 1. 確定要件・対象外

| ID | 要件 | 方針 |
|---|---|---|
| R01 | Multicaサービス | Docker Composeによるセルフホスト |
| R02 | 操作UI | Multica Web UIのみ。Desktop不使用 |
| R03 | 実行環境 | Docker Sandboxes **local** microVM（Docker Cloud Sandboxesではない） |
| R04 | ホストOS | Windows 11 x64 / Apple Silicon macOS |
| R05 | VM配置 | `multica daemon` + 選択したAI CLIをVM内に設置 |
| R06 | ソースコード | VCSのGitリモートからclone/fetch。ホスト共有なし |
| R07 | 成果物 | Gitブランチ、commit、push、PR/MRによって共有 |
| R08 | 隔離 | VM外のホストファイルシステム、ホストDocker、SSH Agent転送を原則禁止 |
| R09 | 並行実行 | 初期は1タスク/daemon。VM数は段階的に増加 |
| R10 | VM管理 | 初期は`sbx`を手動操作。Host Controllerは後から独立導入 |
| R11 | CLI認証 | CodexのDockerホスト側OAuthプロキシを第一候補とし、Multica起動方式との互換性をPoCで確認 |
| R12 | プロトコル | Multica ServerへはTLS上のHTTPSとWebSocket、VCSとモデルAPIへは必要最小限の外向き通信 |

**本設計の対象外**: Multica Desktop、ホスト側のMultica daemon、WSLc/WSL2内の実行代替、VMごとのパススルーGPU、タスク単位の完全自動VM生成、リポジトリ外のローカル未commitデータ取り込み。

## 2. 論理アーキテクチャ

```mermaid
flowchart TB
    USER["ユーザーのブラウザ\nMultica Web UI"] -->|HTTPS| WEB
    subgraph CP["CONTROL PLANE：セルフホスト/外部VCS"]
      WEB["Multica Web"] --> API["Multica API / WebSocket"]
      API <--> DB[(PostgreSQL)]
      VCS["VCS：GitHub / GitLab / Forgejo / Gitea"]
      VCS -->|PR/MR・CI Webhook| API
    end
    subgraph MAC["EXECUTION PLANE：macOS（任意）"]
      SBXM["Docker sbx / sandboxd"]
      subgraph VMM["Mountless Linux microVM"]
        DM["Multica daemon"] --> AM["Codex / Claude Code など"]
        AM --> WM["タスク専用Git checkout"]
      end
      SBXM -->|VMのライフサイクル| VMM
    end
    subgraph WIN["EXECUTION PLANE：Windows 11（任意）"]
      SBXW["Docker sbx / sandboxd"]
      subgraph VMW["Mountless Linux microVM"]
        DW["Multica daemon"] --> AW["Codex / Claude Code など"]
        AW --> WW["タスク専用Git checkout"]
      end
      SBXW -->|VMのライフサイクル| VMW
    end
    API <-->|タスク・結果 / TLS| DM
    API <-->|タスク・結果 / TLS| DW
    WM <-->|clone・fetch・push| VCS
    WW <-->|clone・fetch・push| VCS
```

**注意**: 図は論理配置であり、Server/PostgreSQLと実行ホストを物理的に分ける必要はない。Mac miniにServerを置きWindowsを追加Runnerにする構成と、WindowsにServerを置きMacを追加Runnerにする構成のどちらも可能。Serverホスト側でHTTPS入口を動かし、各Runnerから同じDNS名・証明書で到達させる。Mac mini自身でも実行するなら、Mac側Sandboxを別Runtimeとして登録する。上図のVCSは「開発資産の正本・変更承認」の役割としてControl Planeに置く。同一ホスト・同一ネットワークにVCSが存在することは要求しない。Serverがソースツリー全体を自動的に保持する構成ではない。ただし、タスク本文やAIの返信にコード断片が入ればServerに保存され得る。

### 2.1 コンポーネント別の責務

| 要素 | 実行場所 | 責務 | 保持する機密情報 |
|---|---|---|---|
| Web UI | ブラウザ | 人間の指示・レビュー・Agent/Runtime選択 | セッションCookie |
| Multica Server | Control Plane | タスク、Agent、Runtime、実行履歴、Webhook/API | JWT鍵、VCS連携トークン、DB |
| PostgreSQL | Control Plane | Serverの永続データ | タスク、実行記録、認証関連データ |
| VCS | 任意のGitサーバー | Gitの正本、PR/MR、CI、ブランチ保護 | リポジトリ、デプロイキー/API token |
| Docker `sbx` | Windows/macOS | VMとポリシー・ホスト資格情報プロキシ | Dockerログイン・ホスト資格情報 |
| `multica daemon` | microVM | Runtime登録、タスク取得、Git checkout、CLIの起動、結果報告 | **広権限Multica PAT** |
| Codex等 | microVM | コード編集、テスト、必要なGit操作 | そのVM内からアクセス可能な情報 |
| Host Controller | ホスト・将来 | VM稼働監視、再起動、クリーンアップ | `sbx`操作権限（強権限） |

### 2.2 「登録」の正確な意味

1. `multica daemon`がServerに接続する（CLI設定にサーバーURL、認証済みPATが必要）。
2. daemonはVM内の`PATH`にあるCLI（`codex`等）を検出する。
3. Multicaへ**「daemon ID×CLI/ランタイムプロファイル×Workspace」**に対応するRuntimeが登録される。VMのハイパーバイザーIDを直接登録するわけではない。
4. Web UIで作成したAgentのRuntimeに、その登録済みRuntimeを割り当てる。
5. 新タスクはServerから該当daemonに通知され、daemonがVM内でCLIプロセスを起動する。

識別子は`--daemon-id`（hostname既定）、`--device-name`、`--runtime-name`。VM名との命名規則を一致させる。これらの名前はアクセス制御の境界ではない。

### 2.3 通信境界

| フロー | 最小必要アクセス | インバウンド要件 |
|---|---|---|
| Browser → Web UI | WebのHTTPS | Webを利用者に公開（VPN内可） |
| Browser → API | HTTPS + WebSocket（リバースプロキシ） | APIをブラウザから到達可能にする |
| microVM daemon → API | HTTPS/WebSocket | **microVMのポート公開は不要**。外向き接続で成立 |
| microVM → VCS | HTTPS GitまたはSSH Git | 原則VMへの着信不要 |
| microVM → LLM API | プロバイダーのHTTPS | VMへの着信不要 |
| VCS → Multica API | Webhook HTTPS | VCSからAPIのWebhook URLへ到達できること |
| Host Controller → `sbx` | ホストローカル管理呼び出し | 通常不要 |

自己ホストのComposeはWeb/APIを`127.0.0.1`に公開する。**VM内の`localhost`はMultica Serverの`localhost`ではない**。本構成では、Serverの実到達可能なDNS名を使い、TLSを終端するリバースプロキシを設定する。VCSのWebhook URLも到達性を確認する。

## 3. Windows / macOS共通性

| 項目 | Windows | macOS | 共通化方式 |
|---|---|---|---|
| ホスト | Windows 11 x64 | Apple Silicon macOS | `sbx` CLIに抽象化 |
| 仮想化 | Windows Hypervisor Platform | Apple Silicon仮想化 | Docker Sandboxesに委譲 |
| microVM OS | Linux amd64 | Linux arm64 | 共通のLinux構成。**実行バイナリはアーキ別** |
| Docker Sandboxes | `winget install -h Docker.sbx` | `brew install docker/tap/sbx` | 管理コマンドは概ね共通 |
| AI CLI | ゲスト内にインストール | ゲスト内にインストール | ホストへのNode/Rust等の導入不要 |
| Multica daemon | ゲストのLinux用バイナリ | ゲストのLinux用バイナリ | 同一設定・異なるアーキ |
| VCS | Gitリモート | Gitリモート | ホストの作業ツリーに依存しない |

**対象はローカルSandbox。** Docker Sandboxes CloudのAPI、TTL、テンプレートは別製品・別の制約であり、本書のPoCに混ぜない。

## 4. タスク実行・回収フロー

```mermaid
sequenceDiagram
    actor Human as 利用者
    participant UI as Web UI
    participant API as Multica Server
    participant D as VM内daemon
    participant AI as Codex
    participant G as Git/VCS
    Human->>UI: タスク作成・Agent/Runtime指定
    UI->>API: タスク保存
    API-->>D: キュー通知（daemon側にもポーリング）
    D->>G: repo取得/checkout
    D->>AI: タスクを渡してCLIを起動
    AI->>AI: 実装、テスト、検証
    AI->>G: （承認条件を満たす場合）commit / push / PR
    D-->>API: 実行ログ、返信、状態
    G-->>API: PR/MR・CI Webhook
    API-->>UI: 実行状態、PR/CI
    UI-->>Human: レビュー・承認
```

- **Push・PR作成はMulticaが無条件で強制するものではない。** 権限・指示・承認フローを設計する。
- **VCS連携トークン（Server側）とGit操作資格情報（VM側）は別**。Forgejo/Gitea/GitLabのPR・CIミラーには`MULTICA_VCS_INTEGRATION_ENABLED`と`MULTICA_VCS_SECRET_KEY`が必要。
- Git正本へ未pushの成果は反映されない。VM削除前に未commit・未pushの作業を確認する。

## 5. セキュリティ設計

### 5.1 脅威と対策

| 脅威 | 攻撃可能性・残余リスク | 対策 |
|---|---|---|
| プロンプトインジェクションによるホスト侵害 | VM境界が有効ならホストへの直接アクセスを抑制 | Mountless、ホストマウントなし、共有Skills無効、ホストDocker不可 |
| VM内のMultica PAT窃取 | **残る。** CLIがVM内でsudo可能なら、同一VMのdaemon資格情報を読める可能性 | 専用のMulticaアカウント、必要Workspaceだけ、短い失効運用、別VM、監査。完全解決には認証リレー/仕様変更が必要 |
| Git認証の悪用 | **残る。** VM内に鍵を置けばAIが利用可能 | リポジトリ専用deploy key/PAT、保護ブランチ、レビュー必須、ローテーション |
| 個人用SSH Agentの代理利用 | 既定ではSSH Agent転送が有効 | `sbx settings set ssh.agentForwardingEnabled false`→daemon再起動 |
| 資格情報のモデルAPI送信 | ネットワーク許可先への送信は可能 | DNS/HTTPポリシー、最小権限シークレット、ログ検査。ネットワーク制限だけで完全防止できない |
| 改ざんされたインストーラー・パッケージ | 初期構築時に発生 | Multicaリリース固定、checksums、Kit固定、ロックファイル、署名等を検証 |
| Gitの破壊的操作 | VMからリモートVCSへPush可能 | Protected branch、PR必須、CI、Botの限定権限。VM隔離ではGitサーバーを保護できない |
| Serverの侵害 | ServerはDB/連携トークンを保持 | TLS、管理面の制限、MFA相当の認証、秘匿値/DBのバックアップ、更新 |

### 5.2 認証・秘密情報の配置

| 種類 | 保管場所・方法 | ポリシー |
|---|---|---|
| MulticaのWebセッション | ブラウザCookie | HTTPSでのみ使用 |
| Multica daemonの`mul_` PAT | VM内`~/.multica/config.json` | **広いアカウント権限**。個人本アカウントではなく専用実行アカウントを使用 |
| 実行用`mat_` | サーバー発行、実行時にCLIへ | 実行限定。`mul_`とは別。自動発行・失効 |
| Codexモデル認証 | 第一候補: `sbx`ホスト側OpenAI OAuth / Proxy | **Multica→Codex app-server経路では要E2E試験** |
| VCS連携Token | Server側DBで暗号化 | 読取/API最小権限、鍵`MULTICA_VCS_SECRET_KEY`を保護 |
| VCS push/PR用Token | VM専用のdeploy key/API tokenなど | 可能ならrepoごと。個人SSH秘密鍵や全repo管理PATは使わない |

`sbx secret set openai --oauth`でホストの資格情報ストアに保存する方法はDocker公式にある。ただし、**Dockerが起動する標準Codexセッションと、Multicaが直接起動する`codex app-server`の経路は異なる**。後者がプロキシ認証をそのまま利用できるかを本設計のPoCゲートとする。

### 5.3 多層防御の優先順

1. Mountlessによりホスト共有をなくす。
2. ホストSSH Agent転送と共有Skillsを無効化する。
3. 通信は必要なMultica API、VCS、LLM、必要なパッケージレジストリに限定する。初期診断のみBalancedを使い、本運用は絞る。
4. Server PAT、Git資格情報、モデル資格情報を別々に扱い、権限の再利用を避ける。
5. VCS側の保護ブランチ、PRレビュー、CI、禁止Pushを強制する。
6. VM破棄は成果物の回収を検査後に行う。バックアップはControl Plane側を優先する。

## 6. VMライフサイクルとHost Controller

### Phase 1（今回）：手動管理・VM再利用

```text
ホストの管理者 -> sbx create/exec -> VM内のmultica login/daemon start
                       |
Web UI -> Server -> daemon -> Codex -> VCS -> Server（PR/CI）
```

- タスクを作るたびにControllerは起動しない。
- VMを停止するとRuntimeはオフラインとなる。**ランタイム停止中のタスクはそのRuntimeの復帰を待ち、自動で別VMへ移らない**。
- daemonハートビートは15秒ごと、VM終了時は約3分以内にオフライン判定。実行中の再接続猶予はServer設定`MULTICA_RUNTIME_RECONNECT_GRACE`（既定3h）。
- `sbx exec`は停止中VMを自動起動するが、**VM起動だけではMultica daemonの自動復旧は保証されない**。再起動後に明示的に`multica daemon start`と`status`を実行する。

### Phase 2（任意）：Host Controller

- Windows/macOS上の軽量ツールが`sbx`を呼び出し、VMの`create/start/stop/status/recover`を扱う。
- Web UIのタスクは引き続きServer→daemon経由。Controllerはタスクの指示内容を中継しない。
- 停止VMをタスク作成時に自動起動する機能には、**MulticaからControllerへのイベント/ポーリング/API調整の追加実装**が必要。
- 最初はControllerを入れないことで、制御対象・認証・障害点を少なくする。

### Phase 3（任意）：使い捨てVM

タスクを検知→VM生成→daemon登録→Runtime選択→実行→成果物の検証→VM破棄。標準Multicaだけではこのライフサイクルを自動実行しない。VM待機時間・認証再設定・Runtime識別子・タスクの引き継ぎ制御を追加設計する必要がある。

## 7. デプロイの配置方針

- **推奨**: 常時稼働する独立サーバーまたは管理対象LinuxサーバーでMultica ServerをCompose起動。VCSは既存Gitホスト。Windows/macOSはExecution Plane専用。
- **単一マシンPoCも可能**: Windows/macOSのDocker ComposeでServerとPostgreSQL、`sbx`でVM。ただしServerのホスト`localhost:8080`はVMから見える`localhost:8080`ではない。適切なTLS入口/VPN・DNSで接続する。
- **Mac mini Server + Windows Runner**: Mac mini上にServer/PostgreSQLを1組だけ配置し、Windows Sandbox内のdaemonを同じAPIへ接続する。Mac miniが常時稼働し、WindowsホストとWindows Sandbox VMの両方からServerのDNS・TLSへ到達できることを確認する。WindowsにServerや別DBを作らない。Mac miniにもRunnerを置く場合は、Windows側と異なるdaemon IDで登録する。
- **Windows Server + Mac Runner**: WindowsネイティブのDocker ComposeとCaddyを使い、MacブラウザとMac Sandbox内daemonから同じWeb/API DNS名へ接続する。Windows Firewallで必要なHTTPS受信を許可し、名前解決と証明書信頼をMacホスト・Sandbox VMそれぞれで確認する。WSL2 Serverは既定NATではLAN上のMacから直接到達できないため、mirrored networkingとHyper-V Firewallを設定した場合に限り候補とする。
- タスク・実行履歴は中央Server/DBが管理し、Gitリモートはpush済みのコード成果物を共有する。別OSのVM間で未pushファイルや実行中プロセスは共有されない。
- Web/APIのパブリック露出はリバースプロキシのみに限定。Compose既定の`127.0.0.1`バインドを維持する。
- VCS（Forgejo/Gitea/GitLab）連携はServerのAPIへのWebhook到達性が必要。VCSサーバーがSaaSかセルフホストかは未指定のため、導入手順には両方に共通する方法を採用。

## 8. 受け入れ基準

| ID | 判定条件 | 合格基準 |
|---|---|---|
| A01 | Windows / Mac共通操作 | OS固有なのは`sbx`の導入・CPUアーキのみ |
| A02 | Mountless | `sbx ls`とVM内確認でホストワークスペースが共有されない |
| A03 | Runtime登録 | Web UI上で該当VMのCodex Runtimeがオンライン |
| A04 | 実行場所 | ServerやホストにCodexプロセスがなく、VM内のみで起動 |
| A05 | VCS checkout | VM内のMulticaタスクcheckoutがVCSから取得可能 |
| A06 | Git成果物 | 独立ブランチをpushしPR/MRをレビューできる |
| A07 | 守るべき境界 | ホストSSH Agent、ホストDocker、ホスト個人作業ツリーへアクセス不可 |
| A08 | モデル認証 | Multica経由Codexが実行でき、OAuthプロキシの資格情報露出がないことを検証 |
| A09 | 復旧 | VM停止→起動→daemon再起動→同一Runtime復帰 |
| A10 | 誤操作抑止 | ホスト側daemonが存在せず、Web UIのAgentがVM内Runtimeのみ参照 |
| A11 | 複数OS Runner | WindowsとmacOSのdaemonが異なるIDで同じServerへ登録され、Web UIで個別選択できる |

**判定保留の条件**: A08が失敗した場合は「ホスト側OAuth Proxyによる非露出」という目標は未達。VM内の暫定認証で継続するなら、残余リスクを明記した限定PoCにとどめる。

## 9. 主要なデメリット・設計上の選択

| デメリット | 影響 | 採用判断 |
|---|---|---|
| Server、VCS、VMの3障害領域 | 稼働監視と障害切り分けが複雑 | 許容。独立監視で対応 |
| microVMのメモリ/ディスクコスト | VM数とCLI数に比例 | 1VM・1CLIから開始 |
| VCSへの依存 | VCSが停止するとcheckout/成果物共有に影響 | CI・Gitホストの可用性/バックアップを確保 |
| 毎VMの認証管理 | PAT/鍵の更新と失効が必要 | 専用実行アカウント + Credential Proxy検証 |
| 実行後未push変更の消失 | VM削除時にデータ損失 | Git pushを成果物受け入れ条件とする |
| Mac ARM64とWindows amd64差異 | パッケージやネイティブバイナリの互換問題 | 同じ構成定義、アーキ別アセット |
| `sbx` Kitの仕様変更 | 新規KitはEarly Access | 初期は組み込みCodexテンプレートでPoC。Kit化は後段 |

## 10. 導入前の未確定値（手順書ではプレースホルダー）

| 設定 | 例 | 補足 |
|---|---|---|
| Server Web URL | `https://multica.example.com` | 実際のDNS名に変更 |
| Server API URL | `https://api.multica.example.com` | `/health`、`/readyz`、WebSocketの到達性が必要 |
| VCS | `https://git.example.com` | GitHub/Forgejo/Gitea/GitLabなど |
| リポジトリ | `team/project` | ブランチ保護ルールを設定 |
| Runtime名 | `sbx-codex-01` | VM名とdaemon IDを対応付け |
| Server設置ホスト | 常時稼働Linuxを推奨 | Windows/macOS上でもComposeは動く |
| モデル認証 | `sbx`ホストOAuth | Multica→Codex実行経路の互換性が未確定 |

---

## Reference URLs

1. Multica: Self Hosting — https://github.com/multica-ai/multica/blob/main/SELF_HOSTING.md
2. Multica: Self-host quickstart — https://multica.ai/docs/ja/self-host-quickstart
3. Multica: Daemon and runtimes — https://multica.ai/docs/ja/daemon-runtimes
4. Multica: Security model — https://multica.ai/docs/ja/security-model
5. Multica: Auth and tokens — https://multica.ai/docs/ja/auth-tokens
6. Multica: VCS integration — https://multica.ai/docs/ja/vcs-integration
7. Multica: Project resources — https://multica.ai/docs/ja/project-resources
8. Multica CLI and daemon — https://github.com/multica-ai/multica/blob/main/CLI_AND_DAEMON.md
9. Docker Sandboxes: Git workflows — https://docs.docker.com/ai/sandboxes/workflows/git/
10. Docker Sandboxes: Default security — https://docs.docker.com/ai/sandboxes/security/defaults/
11. Docker Sandboxes: Credentials — https://docs.docker.com/ai/sandboxes/configuration/credentials/
12. Docker Sandboxes: `sbx create` — https://docs.docker.com/reference/cli/sbx/create/
13. Docker Sandboxes: `sbx exec` — https://docs.docker.com/reference/cli/sbx/exec/
14. Docker Sandboxes: `sbx` installation — https://docs.docker.com/ai/sandboxes/install/
15. Multica v0.9.0 release — https://github.com/multica-ai/multica/releases/tag/v0.9.0
