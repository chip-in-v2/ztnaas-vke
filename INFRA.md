# インフラストラクチャとIaC

この文書ではシステムのインフラストラクチャとそれを構築する IaC について説明する。

## アーキテクチャ

- Vultr のVPS上に構築する
- OS には Flatcar Container Linux を使用する
- 検証環境では1台、本番環境では3台のサーバでクラスタを構成する
- クラスタのミドルウェアとして k3s を使用する
- すべてのサーバをコントロールプレーン兼ワーカとしてセットアップする
- クラスタのサーバ間通信のための内部ネットワークを運用する
- k3s に Argo CD を入れて、 Helm チャートを管理する
- Cloudflare の権威DNSを使用してインターネット経由での通信を受け入れる
- 本番環境では Cloudflare のGSLB機能を使用して高可用性を実現する
- Cilium により、グローバルIPで着信した 443/tcp, 443/udp をサービスが動作しているワークロードに振り分ける
- 80/tcp は Listen せずに HSTS でブラウザ側でリダイレクトするようにDNSを設定する
- eBPF として Tetragon を導入する
- ログとメトリックスの保存と解析のために vector, greptimeDB, grafana を導入する
- サーバの管理コンソールや k3s API へのアクセスはインターネットからのアクセスは遮断し、 AWS SSM Agent (Systems Manager Session Manager) 経由で行う
- Keycloak の Master レルムの管理コンソール、Grafana のダッシュボードと ArgoCD の管理コンソールは AWS SSM Agent でポート転送してアクセスする(Codespaces のWeb転送でパスの問題が生じる場合は別途対策を検討する)

## 構築ツール

IaC のツールとしては、Terraform, Ignition(Butane) を使用する。

### 初期インストール

初期インストールは Flatcar Container Linux でデフォルトでサポートされている Ignition を使用する。Ignition の内容については Butane を使用して記述する。Butane は Jinja2 のテンプレートで記述し、 python のスクリプトでレンダリング後 Ingnition に埋め込む。

### ミドルウェア

サーバに k3s を systemd 管理のサービスとしてインストールする。k3s でクラスタを構成し、コンテナのオーケストレーションを行う。

- 全サーバをコントロールプレーン兼ワーカノードとする
- データベースを全サーバにインストールし CloudNativePG などでクラスタ化する
- k3s のHelmチャート管理には Argo CD を使用する

```mermaid
graph TD
  subgraph Systemd [Systemd]
    k3s[k3s.service]
  end

  subgraph k3s-block [k3s Jobs]
    argocd[Argo CD]
    web-app[Web Application BFF]
    api[Web API Server]
    database[DBMS]
    tetragon[Tetragon buult-in]
    observability[Observability built-in<br>vector / greptimedb / grafana]
  end
  
  k3s -->|Manages| k3s-block
  argocd -->|Manages| web-app
  argocd -->|Manages| api
  argocd -->|Manages| database
  argocd -->|Manages| tetragon
  argocd -->|Manages| observability
```

### Helmチャート管理

Argo CD を導入して Helm チャートを管理する。 Helm チャートはインフラ層には稼働監視と eBPF が組み込みチャートとしてインストールされる。
組み込みチャートは Vultr のコンテナレジストリに登録される。チャート登録用のコンテナレジストリは terraform によって作成される。
コンテナレジストリのユーザも terrafom によって作成される。
Argo CD を動作させる前に稼働監視とeBPF のチャートをビルドし、コンテナレジストリに push しておく。ArgoCDにはコンテナレジストリのタグを登録する。登録後 OCI でチャートを pull して初期化する。

### 稼働監視

稼働監視のための vector / greptimedb / grafana が組み込まれており、障害検知、フォレンジックに利用可能である。

#### 解析と蓄積

vector でログとメトリックスを集めて稼働監視を行う。
- ログの解析のために vector, greptimeDB, grafana を導入する
- vector は containerd、k3sデーモンを含むOSレベルのログ、Tetragon のログ、各コンテナのログを収集する
- ログを出力するデーモン、コンテナはできる限り JSON フォーマットのログを出力するように設定する
- grafana のダッシュボードには各種ログを俯瞰できるものを掲載する
- grafana には admin ユーザを環境変数で指定したパスワードで登録しておく
- vector, greptimedb, grafana の設定情報は Helmチャートの ConfigMap から収集され、コントローラによって動的に構成される


### eBPF
eBPF の Tetragon が組み込まれており、サーバでシステムコールレベルの監視を行う。
Tetragonのログを稼働監視で収集できるように Chart の ConfigMap に vector, greptimeDB, grafana の設定を入れる。

### アップデート

FLUO を使用する。（未執筆）

## 構築手順

### 1. 事前準備（サービスのサインアップとパラメータ収集）

本手順を開始する前に、以下のサービスへの登録と設定値の取得が必要です。

1. **Vultr**
   - アカウントを作成し、課金設定を完了します。
   - API キーを生成して控えておきます。
2. **Cloudflare の設定**
   - Cloudflare の管理画面から対象のドメイン (`ZONE`) のDNSゾーンが管理されていることを確認します。
   - Cloudflare の「ダッシュボード」 > 「設定」 > 「アカウント設定.Access管理.アカウントトークン」から API トークンを作成します。（「ユーザ設定.API認証情報.APIトークン」は別のものです。混同しないように注意してください）
   - トークン編集画面の **Permissions (権限)** では、既存のZoneポリシーに加えて **Add policy (ポリシーを追加)** → **Account / Email Routing Addresses / Edit** と **Account / Email Routing Addresses / Read** を追加し、**Account Resources** で対象アカウントを選択してください。Zoneポリシーには **Zone:Read**、**DNS:Edit**、**Email Routing Rules:Read/Edit**、**Zone Settings:Read/Edit** を付与します。`/accounts/{account_id}/email/routing/addresses` はZoneポリシーだけでは認証されず、必ずAccountポリシーとして追加する必要があります。設定変更後、トークンを再発行した場合はCodespacesの `CLOUDFLARE_ACCESS_TOKEN` も更新してください。
   - アカウント ID と発行した API トークンを控えておきます。
   - `ZONE` には、Terraform適用前に既存のMX、SPF、DKIM、DMARCレコードがない状態にしてください。Terraform がCloudflare Email RoutingのDNSレコードを設定します。
3. **AWS (SSM Agent 用 IAM ユーザー / ロール)**
   - サーバへの SSH 接続や k3s API へのアクセスを AWS SSM Session Manager 経由で行うため、AWS アカウント上に IAM ユーザーとロールを準備します。
   - 詳細な手順は [SSM-AGENT.md](./SSM-AGENT.md) を参照してください。
   - Codespaces から AssumeRole 専用で使用する IAM ユーザー (`codespace-access`) のアクセスキー (`AWS_ACCESS_KEY_ID` / `AWS_SECRET_ACCESS_KEY`) と、SSM 操作用のロール (`SSMAgentProvisioner`) の ARN (`AWS_ROLE_ARN`) を控えておきます。
   - SSMノード用ロールにはTerraformで `AmazonSESFullAccess` も付与します。
4. **Amazon SES**
   - `ZONE` に既存のMX、SPF、DKIM、DMARCレコードを残したまま開始しないでください。移行時は既存メールシステムとの役割重複を先に解消します。Cloudflare Email RoutingがapexのMX/SPFレコードを管理します。
   - Amazon SESコンソールで東京リージョン (`ap-northeast-1`) を選び、`ZONE` の **ID の作成（Create identity）** を行います。Identity typeは **Domain**、DKIMはEasy DKIMの既定設定を使用し、表示された3つのCNAMEをCloudflare DNSへ追加してVerifiedを確認します。
   - 作成画面の **デフォルト設定セットの割り当て**、**テナントに割り当てる**、**カスタム MAIL FROM ドメインの使用** は指定不要です。設定セットはイベント収集を導入するまで不要、Tenant機能もこのシステムでは未使用です。カスタムMAIL FROMを設定すると別サブドメインのMX/SPFが必要になるため、今回はSESの標準MAIL FROMを使用します。
   - TerraformはSES identityを作成・検証しません。AWSコンソールでのDomain identity作成と、表示されたDKIM CNAMEのCloudflareへの登録は初回だけ手動で行います。
   - **本番稼働用アクセスのリクエスト（Request production access）** もAWSコンソールから実施し、Terraform適用と同時には実行しません。Sandboxの間は検証先アドレス以外へ送信できません。
   - IAMコンソールでSES送信用ユーザを作成するか、SESコンソールの「SMTP設定」からSMTP認証情報を作成します。送信専用のインラインポリシーで `ses:SendEmail` と `ses:SendRawEmail` だけを許可し、Resourceは `"*"` にします。アクセスキー発行時に表示・CSVダウンロードできるSMTPユーザ名とSMTPパスワードを `SMTP_USER_NAME`、`SMTP_PASSWORD` に設定します。通常のIAMアクセスキーSecretではなく、SMTPへ変換されたパスワードを使用します。
5. **Google reCAPTCHA**
   - [Google reCAPTCHA Admin Console](https://www.google.com/recaptcha/admin/create) で **Challenge (v2)** > **「I'm not a robot」 Checkbox** を作成します。Keycloak標準の登録フォーム用 reCAPTCHA execution はv2 checkboxを前提とします。
   - Label には識別しやすい名前（例: `ZTNaaS production`）を指定し、Domains に `https://` やパスを付けず `spn-manager.master-on.${ZONE}` だけを登録します。
   - Site Key を `KEYCLOAK_RECAPTCHA_SITE_KEY`、Secret Key を `KEYCLOAK_RECAPTCHA_SECRET_KEY` として控えます。両方ともGoogleが発行するペアであり、ランダム生成した値は使用できません。Site Keyはブラウザへ配布される公開値ですが、Secret Keyはブラウザへ配布せずCodespaces SecretおよびKubernetes Secretとして扱います。
   - `ZONE` または `STAGE` ごとに別のManagerホスト名を使用する場合は、各ドメインを同じreCAPTCHA設定へ追加するか、環境ごとにキーを発行して使い分けます。

### 2. GitHub Codespaces の起動と環境変数設定

1. 対象のリポジトリ（本リポジトリ）の Settings ページから `Secrets and variables` > `Codespaces` を開き、以下の環境変数 (Secrets) を登録します。

|環境変数名|意味|例|デフォルト/必須|
|--|--|--|--|
|AWS_ACCESS_KEY_ID|SSM Agent 登録・操作用に AssumeRole する IAM ユーザー (Switch Only) のアクセスキー|AKIAX..X14|必須|
|AWS_SECRET_ACCESS_KEY|上記アクセスキーのシークレット|23DF..X14|必須|
|AWS_ROLE_ARN|SSM Agent のアクティベーション発行や Session Manager 操作のために AssumeRole するロールの ARN|arn:aws:iam::123456789012:role/SSMAgentProvisioner|必須|
|AWS_MFA_SERIAL|`codespace-access` に割り当てた仮想MFAデバイスのARN|arn:aws:iam::123456789012:mfa/codespace-access|必須|
|AWS_REGION|SSM Agent を登録する AWS リージョン|`ap-northeast-1`|必須|
|CLOUDFLARE_ACCOUNT_ID|Cloudflare のアカウントID|be591f7..c14|必須|
|CLOUDFLARE_ACCESS_TOKEN|Cloudflare API アクセストークン (DNS + Email Routing権限)|cfat_v..x14|必須|
|SUPPORT_EMAIL|`support@${ZONE}` からCloudflare Email Routingで転送する実際の受信先。Let's Encryptのアカウント登録にも使用します。|`ops@example.net`|必須|
|SMTP_USER_NAME|Amazon SESのSMTPユーザ名|`AKIA...`|必須|
|SMTP_PASSWORD|Amazon SESのSMTPパスワード|`...`|必須|
|KEYCLOAK_RECAPTCHA_SITE_KEY|テナントオーナ登録のreCAPTCHAサイトキー|`6Lc...`|必須|
|KEYCLOAK_RECAPTCHA_SECRET_KEY|テナントオーナ登録のreCAPTCHAシークレットキー|`6Lc...`|必須|
|STAGE|本番環境の場合は production を指定し、検証環境の場合は staging を指定する |staging|production|
|AUTO_SHUTDOWN_AT_UTC|毎日自動シャットダウンする時刻 (UTC)。systemd OnCalendar 形式 (例: `11:00:00` = 20:00 JST)。未設定の場合は自動シャットダウンなし。|11:00:00|なし|
|VULTR_API_KEY|Vultr API のキー|23DF..X14|必須|
|VULTR_REGION|Vultr リージョンID|`nrt`|`nrt`|
|VULTR_OS_ID|Vultr の Flatcar Container Linux Stable OS ID。未設定時はAPIで自動解決|`2077`|自動解決|
|STEP_CA_URL|step-ca が提供されているURL|`https://step-ca-xyz-abc.a.run.app`|必須|
|STEP_CA_FINGERPRINT|step-ca の Root CA 証明書のフィンガープリント。管理コンソールでCA局の正当性チェックのためにユーザに表示する。|必須|
|JWK_KID|staging のサーバ証明書と全環境のSPNクライアント証明書に使用するJWKプロビジョナーの鍵ID|23DF..X14|必須|
|JWK_PROVISIONER_PASSWORD|JWKプロビジョナーの鍵を復号するためのパスワード|23DF..X14|必須|

JWKプロビジョナーの暗号化秘密鍵は `step-ca` の `/provisioners/{JWK_KID}/encrypted-key` からManagerが発行時に取得します。鍵本体をCodespacesへ登録する必要はなく、一時ファイルは0600で作成して署名後に削除します。
|ZONE|システムのアプリケーションをDNS登録するゾーンゾーン配下の `-on` で終わる名前は Chip-in-v2 で使用するため、そのような名前が登録されていてはならない。|`example.com`|必須|
|VULTR_SERVER_PLAN|Vultr のサーバのプラン名|`voc-g-8c-32gb-160s-amd`|`vc2-6c-16gb`|
|CONSOLE_PASSWORD_HASH|noVNC緊急ログイン用の`core`ユーザーパスワードのSHA-512-cryptハッシュ。平文パスワードを登録しない|`$6$...`|任意|

なお、Codespaces の変数名は小文字が禁止されているため、環境変数名も大文字のみとしています。terraform で利用する変数については postCreateCommand から呼び出されるスクリプトで TF_VAR_ を接頭辞として小文字化した環境変数に転記されます。

`VULTR_OS_ID` を確認するには、Vultr の管理画面ではなくAPIを使用します。`VULTR_API_KEY` が設定されている Codespace で次を実行し、Stable x64 の `id` を確認します。

```bash
curl --fail --silent --show-error \
  -H "Authorization: Bearer ${VULTR_API_KEY}" \
  'https://api.vultr.com/v2/os?per_page=500' |
  python3 -c 'import json,sys; data=json.load(sys.stdin); print(*[item for item in data["os"] if item.get("family") == "flatcar" and item.get("arch") == "x64"], sep="\n")'
```

現在の Stable x64 は ID `2077` です。通常は `VULTR_OS_ID` の設定は不要で、自動解決が利用されます。APIの一覧が変更された場合や明示的に固定したい場合のみ、確認した `id` を Codespaces Secrets の `VULTR_OS_ID` に設定してください。

2. リポジトリの画面に戻り、`Code` > `Codespaces` から新しい Codespace を起動します。
   - `.devcontainer/devcontainer.json` に基づいて Terraform、Butane、Helm、kubectl、AWS CLI、Session Manager plugin、Node.js 22 がインストールされた環境が立ち上がります。
   - `.devcontainer/post_create.py` により、Terraform が利用する環境変数への `TF_VAR_` 参照をシェル起動時に設定します。
   - 運用スクリプトは大文字のCodespaces環境変数からTerraform実行環境を明示的に構成し、秘密値をコマンドライン引数へ露出しません。

### 3. Terraform 初期化
```bash
cd terraform && terraform init && cd ..
```

### 4. SSM エージェントによるポート転送開始

最初に STS Assume Role で権限のあるロールにスイッチし、その認証情報を設定した状態で SSM Agent を起動して kubectl のポート転送をバックグラウンドで起動する。その プロセスIDを ~/.ssm-agent/port-forward-pid に記録する。すでにこのファイルが存在し、かつ、そのプロセスが存在する場合は、警告メッセージを出して何もしない。

```bash
./scripts/connect-ports.py
```

### 5. インフラ構築

terraform で Flatcar Container Linux を Vultr VPS で構築し、k3s をインストールします。
必要に応じて cloudflare にDNSレコードを登録します。
デプロイは SSM activation・VPCなどの基盤、初期ノード、全ノードの3段階で適用し、初期ノードのVPC内IPを後続ノードの参加先として確定します。

```bash
./scripts/deploy.py
```

### 6. ArgoCD ブートストラップ (install-infra-apps)

SSM Run Command で `~/.kube/config` を取得した上で、Cilium、Argo CD、App of Apps と各種マニフェストを適用します。
kubectl には SSM Agent 経由でアクセスします。

`STAGE=staging` の場合、App of Apps の `targetRevision` は `develop` に設定して適用し、`argocd/apps` 内の本リポジトリをsourceとする子Applicationも`develop`を参照します。`STAGE=production` ではApp of Appsと子Applicationはいずれも `main` を参照します。[argocd/bootstrap/app-of-apps.yaml](./argocd/bootstrap/app-of-apps.yaml) の既定値は本番環境の安全側として `main` を維持しています。

```bash
./scripts/install-infra-apps.py
```

実行内容:
1. 初期ノードからkubeconfigをSSM Run Commandで取得し、`~/.kube/config` に保存
2. Ciliumをネットワーク初期化用にHelmで導入し、同じHelm定義をArgo CDへ引き継ぐ
3. Argo CD を導入し、AppProjectとApp of Appsを適用
4. Argo CD、Grafana、Keycloakの管理者パスワードをKubernetesの `initial-admin-secret`、データベースパスワードを `keycloak-db` / `manager-db` に登録・保存し、Cloudflare API token Secret、環境別ACME ClusterIssuerを作成

管理者パスワードはCodespaces Secretsから受け取らず、`install-infra-apps.py` がKubernetes Secretとしてランダム生成します。Secretが既に存在する場合は値を維持するため、再実行してもパスワードは変更されません。Argo CDはチャートが生成する内部用 `argocd-initial-admin-secret` の値を、同一namespaceの `initial-admin-secret` へ複製します。

Keycloak PostgreSQL、Manager PostgreSQLのアプリユーザ、Manager PostgreSQLの `postgres` 管理ユーザも、CodespacesではなくKubernetes Secret内で別々にランダム生成します。Keycloak DBは `identity/keycloak-db`、Manager DBは `manager/manager-db` を使用し、既存Secretがある場合は値を保持します。管理者パスワードとは異なる値が生成されます。

Amazon SESのSMTP認証情報とreCAPTCHAキーは `spn/manager-api` Kubernetes Secretへ登録し、Manager Podからのみ環境変数として参照します。Managerはrealm作成時とMaster設定時にKeycloakへSMTPサーバ、送信元 `support@${ZONE}`、返信先、エラー返信先を設定します。パスワードはGitに保存しません。

ボットによるユーザ登録を防止するため、セルフ登録を許可するのは `master` realmだけです。通常のtenant realmではセルフ登録を無効化し、TenantOwnerからの招待経由でのみユーザを登録できます。`master` realmの新規テナントオーナ登録では、標準のregistration flowをコピーし、パスワード作成executionを削除してGoogle reCAPTCHAを `REQUIRED` とします。コピー元にreCAPTCHA executionがない場合はManagerが追加します。必要なproviderを利用できない場合やキーが設定されていない場合は、登録設定を不完全なまま有効化せずエラーとして停止します。

Master登録フォームの入力項目はメールアドレス、姓、名です。`registrationEmailAsUsername`によりメールアドレスがKeycloakの `username` となり、登録後は `TenantOwner` のdefault roleを付与します。reCAPTCHA通過後はメール所有確認（`VERIFY_EMAIL`）とWebAuthn passwordless登録を順に完了し、初回ログインへ進みます。WebAuthn policyは常駐鍵（discoverable credential）と利用者確認を必須にします。実際にWindows Hello、Google パスワードマネージャ、iCloudキーチェーン、USBセキュリティキー、他端末のQRコードのどれを使えるかは、ブラウザ・OS・認証器のWebAuthn対応範囲に依存します。

Terraformは `support@${ZONE}` を `SUPPORT_EMAIL` へ転送するCloudflare Email Routing address/rule/DNSを管理します。Email RoutingのDNS有効化は `zone_id` だけを指定し、Cloudflareが対象ゾーンのapexとして解釈します。`name = ${ZONE}` を指定すると、Provider/APIが「`ZONE` のサブドメインでなければならない」として422を返すため指定しません。SMTP送信はAmazon SESの `email-smtp.${AWS_REGION}.amazonaws.com:587`、STARTTLS、SMTP認証を使用します。`from`、`replyTo`、SMTP envelope-fromはいずれも `support@${ZONE}` なので、返信とバウンス/エラーはCloudflare Email Routingから `SUPPORT_EMAIL` へ届きます。SESのdomain identity作成、本番稼働用アクセスの申請、SMTP専用IAMユーザ/認証情報の作成は意図的にTerraformへ含めません。

初回適用では、Cloudflareが宛先アドレスのリソース作成後に `SUPPORT_EMAIL` へ確認メールを送ります。メール内の **Verify email address** リンクを開いて承認した後、同じTerraformコマンドを再実行してください。Terraformは作成済みの転送先を再利用し、続けてルールを作成します。未承認の宛先ではCloudflare APIが `2054 Destination address is not verified` を返すため、Terraformだけで確認を自動完了することはできません。メールが届かない場合は迷惑メールを確認し、Cloudflare管理画面のEmail Routingで宛先の状態と確認メール再送信を行ってください。

適用後は ArgoCD が Cilium / cert-manager / step-issuer / Tetragon / FLUO / GreptimeDB / Vector / Grafana / Keycloak / Manager PostgreSQL / SPN core / Manager API とWebダッシュボードを自動デプロイします。ManagerイメージはFastAPIとReact + TypeScript + Viteのマルチステージビルドです。npmの依存バージョンは固定し、lifecycle scriptは実行しません。進捗は以下で確認できます。

Keycloak chart 25.2.0 が固定するBitnami image tagは公式`bitnami`リポジトリから削除され、同一tagが`bitnamilegacy`へ移動しているため、同chartでは`bitnamilegacy/keycloak`と`bitnamilegacy/postgresql`を明示し、検証を`allowInsecureImages`で許可しています。

stagingのSPN Manager証明書はstep-caのPrivate CAであるため、`spn-manager.master-on.${ZONE}` のCloudflare proxyは無効のDNS-onlyです。stagingの443ポートはインターネットから接続可能にし、productionではCloudflare Load BalancerのproxyとCloudflare送信元限定firewallを利用します。stagingをブラウザで開く場合は、step-ca Root CAをクライアント端末のtrust storeへ登録してください。

```bash
kubectl get applications -n argocd
kubectl get pods -n identity
kubectl get pods -n manager
kubectl get pods -n spn
```

SPN Manager Webダッシュボードは `https://spn-manager.master-on.${ZONE}/`、API仕様は `/docs` と [API.md](./API.md)、Keycloakは同一ホストの `/auth` で公開されます。stagingのManager証明書はstep-ca JWK、productionはLet's Encrypt ClusterIssuerを使用します。SPN Agent用client証明書は全環境でstep-ca JWKから発行されます。

```bash
export KUBECONFIG=~/.kube/config
kubectl get applications -n argocd
kubectl get pods -n cert-manager
kubectl get pods -n traefik
```

### 8. k3s API トンネルの停止（オプション）

SSH 接続や k3s API へのアクセスは AWS SSM Session Manager 経由で行われ、パケットフィルタでポートを開放しないため、恒常的な無効化操作は不要である。`allow-ssh` でバックグラウンド起動した k3s API (6443) 用ポートフォワードセッションが残っている場合は、作業完了後に以下で停止しておく。

```bash
./scripts/close-ports.py
```

### 9. OSとk3s sysextのローリングアップデート

本番環境ではFlatcarの自動更新とsystemd-sysupdateの定期実行を無効化しています。`request-update.py`で対象バージョンを指定すると、各ノードへFlatcar OSとk3s sysextをステージするJobを作成し、FLUOが再起動を管理します。

- Staging: 1ノード構成です。更新エージェントがノードをcordonした後、FLUO operator自体も同じノードに再配置できるため、drainエラーにかかわらず再起動まで進みます。
- Production: 3ノード構成です。対象ノードを事前に`reboot-paused`にして更新Jobを実行し、`cordon -> drain`が成功した後にpauseを解除します。FLUOの同時再起動上限は1で、再起動後にReadyかつschedulableになったことを確認してから次のノードへ進みます。drainに失敗した場合はノードをuncordonして再起動をpauseしたまま処理を停止します。

```bash
./scripts/request-update.py \
  --os-version 4459.2.1 \
  --k3s-version v1.37.4+k3s1
```

実行したJobとローリング更新の状態は以下で確認できます。

```bash
kubectl get jobs -n reboot-coordinator
kubectl get nodes -w
kubectl get pods -n reboot-coordinator -w
```

### 10. インフラストラクチャの Web UI 確認

Codespaces から SSM Agent で Kubernetes API へトンネル接続し、Argo CD と Grafana をローカルのポートへ転送できます。

```bash
./scripts/forward-console-ports.py
```

起動後、Codespaces の `PORTS` タブに次のポートが検出されます。ポートの可視性は `Private` のままにし、表示されたURLをブラウザで開きます。

|サービス|ローカルポート|接続先|
|--|--:|--|
|Argo CD|8080|`service/argocd-server:80`|
|Grafana|3000|`service/grafana:80`|

管理コンソールのユーザ名と初期パスワードは、それぞれのnamespaceの `initial-admin-secret` から確認できます。

```bash
# Argo CD
kubectl -n argocd get secret initial-admin-secret -o jsonpath='{.data.username}' | base64 --decode; echo
kubectl -n argocd get secret initial-admin-secret -o jsonpath='{.data.password}' | base64 --decode; echo

# Grafana
kubectl -n observability get secret initial-admin-secret -o jsonpath='{.data.username}' | base64 --decode; echo
kubectl -n observability get secret initial-admin-secret -o jsonpath='{.data.password}' | base64 --decode; echo

# Keycloak
kubectl -n identity get secret initial-admin-secret -o jsonpath='{.data.username}' | base64 --decode; echo
kubectl -n identity get secret initial-admin-secret -o jsonpath='{.data.password}' | base64 --decode; echo
```

いずれの管理ユーザ名も `admin` です。Secret名はnamespace単位で同名に統一されており、値はnamespace間で共有されません（Manager用のKeycloak管理者Secretのみ `identity` から `spn` へ複製されます）。

転送を終了する場合は、UI用ポート転送とSSMトンネルをまとめて停止します。

```bash
./scripts/close-ports.py
```

### インフラの削除

```bash
./scripts/destroy.py
```

## 検証環境を MacOS から利用する方法

step CLI で検証環境用の Root CA 証明書をOSのトラストストアにインストールできます。これにより、ブラウザが検証環境のサーバ証明書を信頼し、アクセスできるようになります。

```zsh
brew install step
step ca bootstrap \
  --ca-url "https://<step-caのURL>" \
  --fingerprint "<Root CAのフィンガープリント>" \
  --install
```

また、以下でアンインストールできます。

```zsh
step certificate uninstall ~/.step/certs/root_ca.crt
brew uninstall step
```
