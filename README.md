# ztnaas-vke
このリポジトリでは、ZTNaaS(Zero Trust Network as a Service) を Vultr VPS 上で実装します。

## ZTNaaS 概要

https://chip-in.net/docs/devSpecification/SPN/overview に記載されている SPN Hub を使用してインターネット上にネットワークハブを構築します。ユーザはコンソールからサービスを登録し、そのサービスのクライアントとサーバを SPN Hub に接続することができます。
SPN Hub からサーバへの接続は SPN エージェントを経由した逆方向の接続となり、インターネットからサイバー攻撃を受けるリスクを回避できます。また、 SPN Hub への接続は mTLS で認証されるため、安全性の高い接続となります。
このように Zero Trust アーキテクチャに沿ったネットワークを SaaS として提供します。

この Codespaces では以下のディレクトリに IaC の開発時に参照すべきコードを Github chip-in-v2 組織から clone しています。

- chip-in-inventory
- docusaurus
- spn-orchestrator-comparison-lab
- spngw
- spnhub
- step-ca-cloud-run

開発中に対象のリポジトリを修正する必要が出た場合にはプルリクエストを作成することにします。

## このリポジトリの実装

初期IaCは以下の構成で実装されています。

- `terraform/`: Vultr VPC・1/3ノード・Firewall・Container Registry、AWS SSM activation、Cloudflare DNS/GSLB/Email Routing、SES利用権限
- `terraform/templates/`: Jinja2 + Butaneで記述したFlatcar/Ignition設定
- `scripts/`: 三段階デプロイ、SSMポート転送、kubeconfig取得、Argo CDブートストラップ、破棄を行うPythonツール
- `argocd/`: Cilium、cert-manager、step-issuer、Tetragon、GreptimeDB、Vector、Grafana、Keycloak、PostgreSQL、SPN core、Manager APIのApp of Apps
- `k8s/`: クラスタ共通リソース、SPN/Gateway、Manager/Gateway、環境別証明書発行テンプレート
- `manager/`: FastAPIとReact + TypeScript + Viteで実装したSPN Manager。Inventory、Keycloak、step-ca、Cloudflareを統合する

## 検証中のSPN Gateway RC

現在、TLS証明書chain対応を検証するため、stagingのSPN Gatewayは [chip-in-v2/spngw#1](https://github.com/chip-in-v2/spngw/pull/1) のRCイメージ `ghcr.io/chip-in-v2/spngw:rc-pr-1` を使用しています。

PR #1 のマージ後、生成されたmain版を確認して [k8s/spn/gateway.yaml](./k8s/spn/gateway.yaml) の image を `ghcr.io/chip-in-v2/spngw:latest` へ戻してください。RCタグは更新検証用で、productionの恒久設定には使用しません。

Codespacesの必須環境変数を設定した後、基本的な構築・確認・削除は次の順序で実行します。

```bash
terraform -chdir=terraform init
# manager/** を main へpush、または Manager image workflow を手動実行
gh workflow run manager-image.yml
./scripts/deploy.py
./scripts/install-infra-apps.py
kubectl get applications -n argocd
```

SSM AgentはFlatcarのsystemd-sysextとして起動し、公開SSHポートを利用しません。作業用のk3s APIトンネルは `./scripts/connect-ports.py` と `./scripts/close-ports.py` で管理します。詳細な変数と前提条件は [INFRA.md](./INFRA.md) を参照してください。

## テナントとレルム

SPN Hub のインベントリでテナントごとにレルムを割り当てます。レルムの名前には小文字英字、数字、ハイフンのみを含むことができます。 ただし、ハイフンで始まることはできません。また、名称 master はSPN管理システム用に予約されているため、使用できません。

## SPN管理システム

SPN管理システムはユーザにテナントの管理機能やSPNの管理機能を提供します。

```mermaid
usecase-beta
direction LR
actor TenantOwner("Tenant Owner")
actor TenantUser("Tenant User")
systemBoundary "ID Manager"
  Register("Register")
  Invite("Invite User")
  Unregister("Unregister")
end
systemBoundary "Tenant Manager"
  Create("Create")
  Delete("Delete")
  ManageService("Manage Service")
  ManageProvider("Manage Provider")
  ManageConsumer("Manage Consumer")
end
TenantOwner --> Register
TenantOwner --> Invite
TenantOwner --> Unregister
TenantOwner --> Create
TenantOwner --> Delete
TenantOwner --> ManageService
TenantOwner --> ManageProvider
TenantOwner --> ManageConsumer
Register <-- TenantUser
Unregister <-- TenantUser
ManageService <-- TenantUser
ManageProvider <-- TenantUser
ManageConsumer <-- TenantUser
```

SPN管理システムは `spn-manager.master-on.${ZONE}` で提供するManager APIとWebダッシュボードです。上部ナビゲーションにはロゴとログインユーザ名、プロフィール／ログアウトメニューがあります。折りたたみ式サイドバーから、概要、テナント、サービス、Provider/Consumer、BFF、ユーザを管理できます。

Web UIはReact、TypeScript、Vite、Tailwind CSS、shadcn/ui互換のUIプリミティブで実装し、Managerコンテナから同じオリジンで配信します。認証はKeycloakのOAuth 2.0 Authorization Code + PKCE（S256）です。初回登録・テナント作成は`master` realm、招待されたユーザはtenant realmでログインします。
ログインユーザにGravatarが登録されている場合、ナビゲーションバーのプロフィールアイコンに表示します。Gravatar未登録または画像取得失敗時はユーザ名のイニシャルを表示し、メールアドレスそのものはGravatarへ送信せず正規化後のSHA-256ハッシュだけを使用します。

主なエンドポイントは `/api/v1/tenants`、`/api/v1/tenants/{tenant}/services`、`.../providers`、`.../consumers`、`.../bffs`、`.../users` です。仕様は[API.md](./API.md)、機械可読なOpenAPIは `/openapi.json`、Swagger UIは `/docs` で参照できます。認証には対象realmで発行されたアクセストークンを使用します。

## サーバ証明書

SPN管理システムは FQDN `spn-manager.master-on.${ZONE}` で提供されます。Kubernetes の cert-manager がサーバ証明書を自動的に発行します。staging では JWK プロビジョナーを利用する step-ca の `StepIssuer` を、本番環境では Let's Encrypt の `ClusterIssuer` を使用します。staging のクライアントでは step-ca の Root CA をトラストストアへ登録してください。

SPN Agent 用のクライアント証明書は環境にかかわらず、step-ca の JWK プロビジョナーと `StepIssuer` から発行します。サーバ証明書とクライアント証明書で issuer の選択は分離されています。

```bash
./scripts/issue-spn-client-certificate.py \
  --name provider-www \
  --common-name provider-www.clients.${ZONE}
```

## 認証

システムの Web コンソールには Keycloak で認証されたユーザのみアクセスできます。Keycloak は SPN Hub のレルムと同じ名前のレルムでそのテナントのユーザを認証します。つまり、テナントの追加・削除に連動して SPN Hub, Keycloak のレルムが追加・削除されます。

Keycloak のユーザID (`username`) はメールアドレスと同一です。各realmでメールアドレスによるログインと「メールアドレスをユーザ名として使用」を有効化し、同一メールアドレスの重複を禁止します。テナントrealmではセルフ登録を無効化し、Manager経由の招待だけを受け付けます。

### テナントオーナのセルフ登録

初回利用者は `master` realm のログイン画面を開き、日本語表示された `新規テナントオーナ登録` を選択します。入力項目はメールアドレス、姓、名です。ユーザ名の入力はなく、メールアドレスがユーザIDになります。登録フォームにはGoogle reCAPTCHA v2 checkboxを必須表示し、登録時に `TenantOwner` を付与します。メール確認リンクからパスキー登録へ進み、そのままログインできます。

パスキーは discoverable credential（常駐鍵）として登録し、Windows Hello、Google パスワードマネージャ、iCloud キーチェーン、USB セキュリティキー、他端末で表示するQRコードから利用できます。使用できる手段はブラウザ、OS、認証器が対応する WebAuthn/FIDO2 の機能によって決まります。再ログイン時はパスキーの選択を試行し、管理者の復旧用ログインは既存のフォームも残します。一般の新規登録/招待ユーザにはパスワードを作成・更新させません。

Keycloak の標準テーマだけでは登録ボタン文言を realm 単位で上書きできないため、Keycloak chart のConfigMapから `ztnaas` login theme をマウントして日本語文言を差し替えます。

### 招待ユーザ

TenantOwner はメールアドレス、姓、名、ロールを入力して招待します。招待されたユーザの `username` と `email` は入力したメールアドレスになります。招待メールのURLではメール確認後にパスキーを登録し、登録完了後はパスキーでログインします。招待処理は `UPDATE_PASSWORD` required action を送らず、`VERIFY_EMAIL` と `webauthn-register-passwordless` だけを要求します。招待完了のredirect先はManager OIDC clientに紐づけます。

Keycloakの招待・確認・招待受諾メールはAmazon SESのSMTPから送信し、from、返信先、エラー返信先（SMTP envelope-from）は `support@${ZONE}` に設定します。Cloudflare Email Routingが `support@${ZONE}` 宛の返信とバウンスを `SUPPORT_EMAIL` に転送します。TerraformはEmail RoutingとSSMノードロールのSES権限を管理します。SES identity作成、本番稼働用アクセス申請、SMTP IAMユーザ作成はAWSコンソールで行い、SMTPユーザ名とパスワードだけをCodespaces Secretsへ登録します。

## テナント管理

以下にテナント管理、ユーザ管理のユースケースの手順を示します。

### テナント作成手順

最初の利用者はmaster Keycloak realmに登録します。`POST /api/v1/tenants`でテナントを作成すると、Managerは同名のKeycloak realmとInventory realmを作成し、作成者のsubjectをTenantOwnerとしてManager DBへ保存します。名称は小文字英数字とハイフンのみで、`master`は予約されています。

```bash
curl -X POST "https://spn-manager.master-on.${ZONE}/api/v1/tenants" \
  -H "Authorization: Bearer ${ACCESS_TOKEN}" \
  -H 'Content-Type: application/json' \
  -d '{"name":"acme","title":"Acme"}'
```

削除はTenantOwnerまたはTenantManagerが `DELETE /api/v1/tenants/{tenant}` を実行します。ManagerはInventory realm、Keycloak realm、配下のManager DBレコードを削除します。

### ユーザ招待手順

TenantOwnerは `POST /api/v1/tenants/{tenant}/users/invite` で招待します。ManagerはKeycloakへ姓・名・メールアドレスを含むユーザを作成してroleを付与し、メール確認・WebAuthn登録のrequired actionsを送信します。

```bash
curl -X POST "/api/v1/tenants/acme/users/invite" \
  -H "Authorization: Bearer ${ACCESS_TOKEN}" \
  -H 'Content-Type: application/json' \
  -d '{"email":"user@example.com","first_name":"Taro","last_name":"Yamada","role":"TenantUser","redirect_uri":"https://spn-manager.example.com/login"}'
```

`PATCH /api/v1/tenants/{tenant}/users/{userId}` の `enabled` で無効化・有効化し、`DELETE .../users/{userId}` で削除します。ユーザ一覧は同じプレフィックスの `GET /users` です。TenantOwner/TenantManagerのみ管理操作を実行でき、TenantUserは閲覧のみ可能です。

テナントと結びつかないユーザも自身のアクセストークンで `DELETE /api/v1/profile` を呼び出し、issuer realmから自身のsubjectを解決してKeycloakユーザを削除できます。

## サービス管理

テナントが作成されると、そのテナント内のサービスを管理できるようになります。サービス管理のユースケースを利用できる役割(Role)はオーナー(TenantOwner)、サービス管理者(TenantManager)であり、利用者(TenantUser) は利用できません。
以下にサービス管理のユースケースの手順を示します。

### サービス追加手順

TenantOwnerまたはTenantManagerは `POST /api/v1/tenants/{tenant}/services` でサービスを作成します。Manager DBへ保存後、対応するInventory Serviceへ同期します。取得・変更・削除は `GET`、`PUT`、`DELETE /api/v1/tenants/{tenant}/services/{serviceId}` です。

```bash
curl -X POST "https://spn-manager.master-on.${ZONE}/api/v1/tenants/acme/services" \
  -H "Authorization: Bearer ${ACCESS_TOKEN}" \
  -H 'Content-Type: application/json' \
  -d '{"name":"www","title":"Web service","hub":"hub1"}'
```

### プロバイダ追加手順

`POST /api/v1/tenants/{tenant}/services/{serviceId}/providers` でプロバイダを登録します。Managerはstep-caの `/provisioners/{kid}/encrypted-key` からJWK暗号化鍵を取得し、5分有効の証明書発行JWTを署名して返します。レスポンスにはCA URLとRoot CA fingerprintも含まれます。

利用者はJWTを受け取った後、step CLIでクライアント証明書を発行してSPN Provider Agentへ設定します。証明書の既定有効期間はstep-caのプロビジョナー設定に従い、失効後はX5Cで更新できます。Manager APIの一覧にはactive/revoked状態を保存し、失効済みも識別できます。

```bash
curl -X POST "https://spn-manager.master-on.${ZONE}/api/v1/tenants/acme/services/1/providers" \
  -H "Authorization: Bearer ${ACCESS_TOKEN}" \
  -H 'Content-Type: application/json' \
  -d '{"name":"www-primary","common_name":"provider-www.clients.example.com"}'
```

### プロバイダ抹消手順

`DELETE /api/v1/tenants/{tenant}/services/{serviceId}/providers/{providerId}` を実行します。ManagerはDB上の状態をrevokedにし、Inventory Serviceのprovider参照からCNを外すため、該当providerは新規接続できなくなります。既存証明書の失効一覧はInventory/Manager DBの状態から判定できます。

### コンシューマ追加手順

コンシューマは `POST /api/v1/tenants/{tenant}/services/{serviceId}/consumers` で登録します。レスポンスと証明書発行手順はプロバイダと同じで、ManagerはInventory Serviceのconsumers一覧へCNを追加します。失効は `DELETE .../consumers/{consumerId}` です。

### コンシューマ抹消手順

`DELETE /api/v1/tenants/{tenant}/services/{serviceId}/consumers/{consumerId}` を実行します。Managerは状態をrevokedにし、Inventory Serviceのconsumers一覧からCNを削除します。

## BFF 管理

テナントが作成されると、そのテナントのBFFを管理できるようになります。BFFを作成して SPN Hub 経由でサービスに HTTP リクエストを転送できます。また、テナントの Keycloak を使用して認証することもできます。その場合、テナントのすべてのユーザがログインできます。
以下にBFF管理のユースケースの手順を示します。

### BFF 追加手順

`POST /api/v1/tenants/{tenant}/bffs` でBFFを作成します。入力した `service_id` に対応するSPN Serviceをupstreamとして、Managerは次を作成します。

- `${bff}.${tenant}-on.${ZONE}` のCloudflare CNAME
- stagingではstep-ca、productionではLet's Encryptのサーバ証明書
- step-ca JWK `StepIssuer` を使うSPN consumerクライアント証明書
- `consumer` agent DeploymentとClusterIP Service
- Inventory VirtualHost/RoutingChain
- 必要な場合はtenant Keycloak realm内のOIDC client

```bash
curl -X POST "https://spn-manager.master-on.${ZONE}/api/v1/tenants/acme/bffs" \
  -H "Authorization: Bearer ${ACCESS_TOKEN}" \
  -H 'Content-Type: application/json' \
  -d '{"name":"admin","service_id":1,"common_name":"admin.clients.example.com","use_keycloak":true}'
```

BFFの更新は `PUT /api/v1/tenants/{tenant}/bffs/{bffId}`、削除は `DELETE` です。削除時はconsumer Deployment/Service、証明書、Cloudflare DNS、Keycloak client、Inventory virtual host/routing chainをまとめて削除します。

## 利用例1: MacOS の VNC 画面共有

MacOS の VNC 画面共有を SPN Hub 経由にする例について説明します。サーバ側、クライアント側ともに SPN Agent を導入し、サーバ側は QUIC の逆接続トンネリング、クライアント側はQUICの準接続トンネリングでクラウド上の SPN Hub に接続して利用します。mTLS 認証によりプライベートな接続を確保します。画面共有（VNC）デーモンに対するネットワーク接続を遮断した状態で利用できるので安全性が高まります。

### セットアップ手順1. サービス登録

テナントを `test` として作成し、サービス `vnc-share-1` を登録します。`POST .../providers` と `POST .../consumers` のレスポンスから、それぞれの証明書発行JWT、CA URL、Root CA fingerprintを取得します。Manager APIは両endpointをManager PostgreSQLへ記録し、Inventory Serviceのprovider/consumers CNへ同期します。

### セットアップ手順2. サーバ側VNC共有の設定

サーバ側に SPN エージェントをインストールします。

```zsh
brew tap chip-in-v2/tap
brew install step spnagent
step ca bootstrap \
  --ca-url "https://<step-caのURL>" \
  --fingerprint "<CAのフィンガープリント>"
spnagentctl set-up spn-manager.master-on.${ZONE}
step ca certificate \
  "<証明書に含めるコモンネームやSAN>" \
  ~/Library/LaunchAgents/spnagent/certs/client.crt \
  ~/Library/LaunchAgents/spnagent/certs/client.key \
  --token "<取得済みのJWT>"
spnagentctl provider add ${PROVIDER_ID} ${PORT_NUMBER}
```

spnagentctl set-up は SPN Hub のパラメータ情報を ~/LibraryLaunchAgents/spnagent/config.json に設定します。
spnagentctl provider add は spnagent を LaunchAgent として登録します。エージェントは Comsumer からの接続があると、 127.0.0.1:${PORT_NUMBER} に接続して、トンネリングします。
このエージェントはユーザがログインしている間しか動作しませんので、注意が必要です。ログインして画面ロックしている状態にしてください。マシンがスリープしないように MacOS を設定してください。

MacOS に HDMI デバイスが接続されていない場合、以下の課題があります。
- HDMI デバイスに画面が表示されてしまい、操作内容が他人に見られるのが気になる
- Macbook のクラムシェルモードで VNC画面共有ができない
- Mac Mini で性能が劣化したり、解像度が低くなってしまう場合がある
これらを回避するためにダミーHDMIデバイス（HDMIダミープラグ／仮想ディスプレイエミュレータ）を使用することをお勧めします。

### セットアップ手順3. クライアント側VNC接続の設定

クライアント側に SPN エージェントをインストールします。

```zsh
brew tap chip-in-v2/tap
brew install step spnagent
step ca bootstrap \
  --ca-url "https://<step-caのURL>" \
  --fingerprint "<CAのフィンガープリント>"
spnagentctl set-up spn-manager.master-on.${ZONE}
step ca certificate \
  "<証明書に含めるコモンネームやSAN>" \
  ~/Library/LaunchAgents/spnagent/certs/client.crt \
  ~/Library/LaunchAgents/spnagent/certs/client.key \
  --token "<取得済みのJWT>"
spnagentctl consumer add ${CONSUMER_ID} ${PORT_NUMBER}
```

spnagentctl set-up は SPN Hub の情報を ~/LibraryLaunchAgents/spnagent/config.json に設定します。
spnagentctl consumer add は spnagent を LaunchAgent として登録します。エージェントは  127.0.0.1:${PORT_NUMBER} を listen し、接続があるとSPN Hub 経由で Provider に接続してトンネリングします。

### セットアップ手順4. 接続テスト

クライアント側で以下の手順で共有画面を開くことができることを確認してください。

1. Finder を開き、Cmd + K（「サーバへ接続」）を押します。
2. サーバアドレスに vnc://127.0.0.1:15900（ポート番号はエージェント側の設定に合わせる）を入力し、「接続」をクリックします。
3. 確認方法: 画面共有の認証ダイアログ（ユーザ名・パスワード入力画面）が表示されれば、トンネリング経由の接続に成功しています。

## 利用例2: インフラ系管理コンソールへのアクセス

SPN Hub を ArgoCD や Grafana などインフラを管理するためのコンソールを Web に公開するために使います。それらのサーバはコンテナ内で 127.0.0.1 にバインドし、サイドカーで spnagent を動かして SPN Hub に Provider として接続します。作業者はインターネット経由で BFF にアクセスし、SPN Hub 経由でそれらにアクセスします。通常時は公開せずに作業時のみアクセス可能にするJITアクセスは将来対応です。現在はBFFを作成すると常時到達可能になります。

### セットアップ手順1. サービス登録

テナント `test` にサービス `argocd` を作成し、ArgoCD Podまたは同一namespaceのsidecarが接続するproviderを登録します。Managerのprovider登録APIから取得したJWTでSPN providerクライアント証明書を発行します。

### セットアップ手順2. SPNエージェントコンテナイメージを作成

Providerは `ghcr.io/chip-in-v2/spnagent/provider:latest` を使用し、`FORWARD_ADDRESS=127.0.0.1:<ArgoCD port>`、`SPN_HUB_HOSTNAME=spn-hub.${ZONE}`、step-ca発行済みクライアント証明書を設定します。BFF側のconsumerはManager APIがDeploymentとして生成します。

### セットアップ手順3. BFFの作成

`POST /api/v1/tenants/test/bffs` で `service_id` に `argocd` のID、`name=argocd`、`use_keycloak=true` を指定します。Managerはconsumer client証明書、BFFサーバ証明書、Cloudflare CNAME、Keycloak OIDC client、Inventory routeを作成します。

### セットアップ手順4. 接続テスト

ブラウザで、https://argocd.test-on.${ZONE} 接続テストを行います。