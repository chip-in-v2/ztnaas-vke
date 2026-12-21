# Airgapped Updates用リポジトリサーバ

このリポジトリでは Vultr 上に構築するため、 Airgapped Updates は必要ありません。この文書は参考情報です。実装に反映しないでください。

Nebraska とコンテナレジストリ（加えて、静的ファイル配信用の簡易 HTTP サーバー機能）を備えた管理サーバーを閉域網（エアギャップ環境）内に 1 台置くことで、インターネットに一切接続せずに Flatcar Linux + k3s の初期インストールからその後のアップデートまで完全に完結できます。

インターネット接続環境とほぼ同じ宣言的な構成（Butane / Ignition）で、閉域網での初期構築を行うための全体像と設計のポイントを整理します。

---

### 1. 閉域網（エアギャップ）管理サーバーに持たせる役割

管理サーバー（Docker Compose や単体 k3s などで構築）には、以下の 3 つの役割を集約させます。

1. **Nebraska（OS アップデート管理＆ペイロード配信）**
* 通常、Nebraska はメタデータ（どのバージョンを配信するか）だけを返し、実際の OS イメージ（`flatcar_production_update.gz`）は公式のリリースサーバーからダウンロードさせます。
* 閉域網では、**Nebraska 自身にペイロードファイルのホスト機能（`--host-flatcar-packages` オプション等）を有効化**し、持ち込んだ `.gz` ファイルを直接配信させます。


2. **コンテナレジストリ（Harbor / Registry / Zot など）**
* k3s が起動時に必要とするシステムコンテナ（CoreDNS, Pause, Traefik, Local-path-provisioner など）や、FLUO・ワークロード用のコンテナイメージをすべて格納します。


3. **静的ファイルサーバー（Nginx 等 / Nebraska と同居可）**
* 以下の 2 種類のファイルを HTTP/HTTPS で配信するために使います（Nebraska の静的配信パスに相乗りさせることも可能です）。
* **初期インストール用 OS イメージ:** `flatcar_production_image.bin.bz2`（および署名ファイル `.sig`）
* **k3s の `sysext` イメージ:** `k3s-<version>.raw`（および `systemd-sysupdate` 用の `SHA256SUMS` ファイル）

---

### 2. 初期インストールから起動までの流れ（インターネット不要）

外部から持ち込んだファイルを管理サーバーに配置したあと、各ノードの初期構築は以下の手順で進みます。

1. **Flatcar ライブ環境での起動とインストール:** PXE / ISO ブート.
対象サーバーを Flatcar の ISO イメージまたは PXE ブートで起動します。`flatcar-install` コマンドに `-b http://<管理サーバー>/images`（ローカルイメージのベース URL）と `-i ignition.json` を指定してディスクへインストールします。これにより、公式サーバーへ一切アクセスせずローカルから OS イメージを取得します。
*Verification:* インストール完了後に再起動し、SSH でログインして `cat /etc/os-release` で指定バージョンの Flatcar が起動していることを確認します。


2. **Nebraska・ローカルレジストリ・sysext の自動構成:** Ignition による初期設定.
初回起動時に Ignition が実行され、以下の設定が自動的に書き込まれます。

* `/etc/flatcar/update.conf` に `SERVER=https://<管理サーバー>/v1/update/` を設定
* `/etc/rancher/k3s/registries.yaml` にコンテナレジストリのミラー設定（`docker.io` や `registry.k3s.io` を管理サーバーのレジストリへリダイレクトする設定）を配置
* `/etc/sysupdate.d/` に管理サーバーの HTTP パスを参照する設定を配置
*Verification:* `/etc/rancher/k3s/registries.yaml` と `/etc/flatcar/update.conf` が意図通り配置されていることを確認します。


3. **sysext 取得と k3s クラスタの自動起動:** 初回ブート完了時.
以前のターンで確認した `systemd` の依存関係に従い、初回起動時に `systemd-sysupdate` が管理サーバーから `k3s.raw` を取得・マウントし、`k3s` サービスが起動します。k3s は `registries.yaml` を参照し、管理サーバーのコンテナレジストリからシステム Pod のイメージを Pull してクラスタを立ち上げます。
*Verification:* `kubectl get nodes` および `kubectl get pods -A` を実行し、全ノードが `Ready` になりシステム Pod がすべて `Running` になることを確認します。

---

### 3. インターネット接続時と同じ感覚で運用するための重要な設定

閉域網でも Butane（Ignition）の記述をインターネット接続時とほぼ共通化するためのポイントです。

* **k3s の `registries.yaml` による透過的なミラーリング**
マニフェスト内のイメージ名（例: `rancher/mirrored-coredns-coredns:...`）をすべて書き換える必要はありません。Flatcar 側に以下のファイルを Ignition で配置するだけで、k3s（containerd）が自動的に閉域網レジストリを見に行くようになります。
```yaml
# /etc/rancher/k3s/registries.yaml
mirrors:
  docker.io:
    endpoint:
      - "https://registry.internal.local"
  registry.k3s.io:
    endpoint:
      - "https://registry.internal.local"

```


* **k3s のエアギャップ用イメージアーカイブ（`k3s-airgap-images-amd64.tar.zst`）の活用**
k3s の公式リリースページでは、k3s が内部で使う全システムイメージを 1 つにまとめた `.tar.zst` ファイルが配布されています。このファイルを閉域網へ持ち込み、管理サーバーのコンテナレジストリへ一括プッシュ（`ctr` や `skopeo` 等を使用）すれば、イメージの取りこぼしを防げます。
* **プライベート CA 証明書の配布**
管理サーバーで社内認証局（プライベート CA）の TLS 証明書を使う場合、Ignition の `storage.files` で `/etc/ssl/certs/internal-ca.pem` に証明書を配置し、`update-ca-certificates` を実行させる設定を入れておくと、OS（`update-engine` / `systemd-sysupdate`）と k3s（`containerd`）の両方がエラーなく HTTPS 通信できるようになります。