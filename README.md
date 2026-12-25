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

- `terraform/`: Vultr VPC・1/3ノード・Firewall・Container Registry、AWS SSM activation、Cloudflare DNS/GSLB
- `terraform/templates/`: Jinja2 + Butaneで記述したFlatcar/Ignition設定
- `scripts/`: 三段階デプロイ、SSMポート転送、kubeconfig取得、Argo CDブートストラップ、破棄を行うPythonツール
- `argocd/`: Cilium、cert-manager、Tetragon、GreptimeDB、Vector、Grafana、FLUOのApp of Apps
- `k8s/`: クラスタ共通リソースと環境別証明書発行テンプレート

Codespacesの必須環境変数を設定した後、基本的な構築・確認・削除は次の順序で実行します。

```bash
terraform -chdir=terraform init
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

SPN管理システムのダッシュボードには上部にナビゲーションバーがあります。ナビゲーションバーには左寄せで[ロゴ](./logo.png)があり、右寄せでログインしている利用者名が表示されます。利用者名をクリックするとプロフィールとログアウトのメニューが表示され、それぞれ Keycloak のマイページとログアウトへのリンクとなっています。
折りたたみ式サイドバーがついていて、さまざまな機能を呼び出せます。

## サーバ証明書

SPN管理システムは FQDN spn-manager.master-on.${ZONE} で提供されます。k8s の Cert Manager でサーバ証明書が自動的に付与されます。本番環境では Lets Encrypt から ACME DNS-01 プロトコルで取得されます。検証環境では step-ca から発行されたものを使用しますので、クライアントのトラストストアに step-ca の Root CA の証明書を登録しておく必要があります。

## 認証

システムの Web コンソールには Keycloak で認証されたユーザのみアクセスできます。Keycloak は SPN Hub のレルムと同じ名前のレルムでそのテナントのユーザを認証します。つまり、テナントの追加・削除に連動して SPN Hub, Keycloak のレルムが追加・削除されます。

## テナント管理

以下にテナント管理、ユーザ管理のユースケースの手順を示します。

### テナント作成手順

以下の手順でテナントを作成できます

1. SPN管理システムにアクセスします
2. KeyCloak のログイン画面でユーザ登録を選択します
3. ユーザ情報を入力します
4. メールアドレス確認要のメールを受け取り、登録確認用のURLをクリックます
5. パスワードとパスキーを登録してログインを完了します
6. ダッシュボードで「テナント作成」をクリックします（テナントと結びつけられていない間はそれしかできません）
7. テナント情報を入力してテナントを作成します

登録したユーザはテナントに対してオーナー(TenantOwner)としてアクセスできます。

### テナント削除手順
（未執筆）

### ユーザ招待手順

テナントのオーナはユーザを招待できます。

1. ログインしてダッシュボードにアクセスします
2. ダッシュボードのユーザ一覧ガジェットにアクセスし、「招待」をクリックします
3. ユーザの情報を入力して「招待」をクリックします
4. 招待したユーザに招待のメールが届きます
5. 招待されたユーザはメールのURLをクリックして初期登録画面にアクセスします（有効期限はメール発信後3日です）
6. 招待されたユーザはパスワードとパスキーを登録してログインを完了します

ユーザの役割(Role)にはオーナー(TenantOwner)、サービス管理者(TenantManager)、利用者(TenantUser) があります。

### テナントユーザ無効化手順
（未執筆）

### テナントユーザ有効化手順
（未執筆）

### テナントユーザ削除手順
（未執筆）

### 孤児ユーザ削除手順
テナントと結びつけられていないユーザはユーザ一覧ガジェットにアクセスできませんが自分自身を削除できます。
（未執筆）

## サービス管理

テナントが作成されると、そのテナント内のサービスを管理できるようになります。サービス管理のユースケースを利用できる役割(Role)はオーナー(TenantOwner)、サービス管理者(TenantManager)であり、利用者(TenantUser) は利用できません。
以下にサービス管理のユースケースの手順を示します。

### サービス追加手順

以下の手順でサービスを追加できます。

1. ログインしてダッシュボードにアクセスします
2. ダッシュボードのサービス一覧ガジェットにアクセスし、「新規作成」をクリックします
3. テナントの情報を入力して「新規作成」をクリックします

### サービス削除手順

（未執筆）

### プロバイダ追加手順

以下の手順でプロバイダを追加できます。

1. ログインしてダッシュボードにアクセスします
2. ダッシュボードのサービス一覧ガジェットでで対象となるサービスの「編集」アイコンをクリックします
3. サービス管理ガジェットが開き、プロバイダの一覧とコンシューマの一覧が表示されます
4. 「プロバイダの登録」をクリックします
5. プロバイダの情報を入力して「登録」をクリックします
6. クライアント証明書発行用の JWT と Root CA のフィンガープリントが表示されます
7. プロバイダを実装するサーバ側で step CLI にそのJWTを渡してクライアント証明書を発行します
8. 発行されたクライアント証明書を使用して SPN Hub に接続します

証明書の有効期限は 75 日ですが、そのクライアント証明書を使用して、証明書を更新できます。有効期限が切れたプロバイダは一覧に表示されなくなります。サービス管理ガジェットで「無効なものも表示する」アイコンをクリックすると、期限切れのプロバイダや抹消されたプロバイダも表示されます。

### プロバイダ抹消手順

プロバイダのクライアント証明書の有効期限が残っている状態でもプロバイダを抹消してクライアント証明書を失効させることができます。

1. ログインしてダッシュボードにアクセスします
2. ダッシュボードのサービス一覧ガジェットでで対象となるサービスの「編集」アイコンをクリックします
3. サービス管理ガジェットが開き、プロバイダの一覧とコンシューマの一覧が表示されます
4. 対象となるプロバイダの「抹消」アイコンをクリックします
5. 確認ダイアログで「はい」をクリックします

### コンシューマ追加手順

以下の手順でサービスを追加できます。

1. ログインしてダッシュボードにアクセスします
2. ダッシュボードのサービス一覧ガジェットでで対象となるサービスの「編集」アイコンをクリックします
3. サービス管理ガジェットが開き、プロバイダの一覧とコンシューマの一覧が表示されます
4. 「コンシューマの登録」をクリックします
5. コンシューマの情報を入力して「登録」をクリックします
6. クライアント証明書発行用の JWT と Root CA のフィンガープリントが表示されます
7. コンシューマを実装するサーバ側で step CLI にそのJWTを渡してクライアント証明書を発行します
8. 発行されたクライアント証明書を使用して SPN Hub に接続します

証明書の有効期限は 75 日ですが、そのクライアント証明書を使用して、証明書を更新できます。有効期限が切れたコンシューマは一覧に表示されなくなります。サービス管理ガジェットで「無効なものも表示する」アイコンをクリックすると、期限切れのコンシューマや抹消されたコンシューマも表示されます。

### コンシューマ抹消手順

コンシューマのクライアント証明書の有効期限が残っている状態でもコンシューマを抹消してクライアント証明書を失効させることができます。

1. ログインしてダッシュボードにアクセスします
2. ダッシュボードのサービス一覧ガジェットでで対象となるサービスの「編集」アイコンをクリックします
3. サービス管理ガジェットが開き、プロバイダの一覧とコンシューマの一覧が表示されます
4. 対象となるコンシューマの「抹消」アイコンをクリックします
5. 確認ダイアログで「はい」をクリックします

## BFF 管理

テナントが作成されると、そのテナントのBFFを管理できるようになります。BFFを作成して SPN Hub 経由でサービスに HTTP リクエストを転送できます。また、テナントの Keycloak を使用して認証することもできます。その場合、テナントのすべてのユーザがログインできます。
以下にBFF管理のユースケースの手順を示します。

### BFF 追加手順

以下の手順でBFFを追加できます。受信すためのFQDNを指定する必要があります。検証環境では step-ca でサーバ証明書を取得します。BFFを作成すると ${BFF名}.${テナント名}-on.${ZONE}というFQDNで API Gateway のIPアドレスが登録されます。本番環境では Lets Encrypt から HTTP-01 でサーバ証明書を指定します。BFFは登録されているFQDNにマッチしないサーバ名でアクセスすると TLS の接続ネゴシエーションに失敗するようになっています。

1. ログインしてダッシュボードにアクセスします
2. ダッシュボードのBFF一覧ガジェットにアクセスし、「新規作成」をクリックします
3. BFFの情報を入力して「新規作成」をクリックします

BFF のアップストリームとして HTTP/1.1 を受信するサービスを指定できます。BFF は SPN Consumer Agent に対してリクエストをプロキシ転送します。SPN Comsumer Agent は SPN Hub 経由でサービスに接続します。

### BFF 変更手順
(未執筆)

### BFF 削除手順
(未執筆)

## 利用例1: MacOS の VNC 画面共有

MacOS の VNC 画面共有を SPN Hub 経由にする例について説明します。サーバ側、クライアント側ともに SPN Agent を導入し、サーバ側は QUIC の逆接続トンネリング、クライアント側はQUICの準接続トンネリングでクラウド上の SPN Hub に接続して利用します。mTLS 認証によりプライベートな接続を確保します。画面共有（VNC）デーモンに対するネットワーク接続を遮断した状態で利用できるので安全性が高まります。

### セットアップ手順1. サービス登録

テナントを test という名前で作成し、サービスを vnc-share-1 と言う名前で登録し、プロバイダとコンシューマを登録し、それぞれのクライアント証明書発行用の JWT と Root CA のフィンガープリントを控えます。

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

SPN Hub を ArgoCD や Grafana などインフラを管理するためのコンソールを Web に公開するために使います。それらのサーバはコンテナ内で 127.0.0.1 にバインドし、サイドカーで spnagent を動かして SPN Hub に Provider として接続します。作業者はインターネット経由で BFF にアクセスし、SPN Hub 経由でそれらにアクセスします。通常時は公開せずに作業時のみアクセス可能にする（JITアクセス）ことも可能です（今回は実装しない）。

### セットアップ手順1. サービス登録

テナントを test という名前で作成し、サービスを argocd と言う名前で登録し、プロバイダを登録し、クライアント証明書発行用の JWT と Root CA のフィンガープリントを控えます。

### セットアップ手順2. SPNエージェントコンテナイメージを作成

コンテナイメージは scratch に spnagent のバイナリを入れます。パラメータは環境変数で設定します。

### セットアップ手順3. BFFの作成

インフラ系管理コンソール用のBFFを argocd と言う名前で作成します。テナントの Keycloak と認証連携させます。

### セットアップ手順4. 接続テスト

ブラウザで、https://argocd.test-on.${ZONE} 接続テストを行います。