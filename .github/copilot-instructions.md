---
description: IaC code style for the project.
---
# devcontainer.json の設定について
必要なツールは devcontainer.json でインストールするようにしてください。
devcontainer.json のベースイメージは公式のものを使用してください。
devcontainer.json でソフトウェアをインストールするときは postInstallCommand でのインストールよりも features でのインストールを優先してください。
postInstallCommand で実行するスクリプトやログインスクリプトなどターミナルから実行するスクリプトはできる限りシェルを避けて python で記述してください。
スクリプトではエラーハンドリングを適切に行い、ログを出力するようにしてください。
秘密情報や環境依存パラメターは Codespaees の`Secrets and variables`に登録します。`Secrets and variables`の変数名は小文字が禁止されているため、環境変数名も大文字のみのものとする必要があります。terraform で利用する変数については postCreateCommand から呼び出されるスクリプトで TF_VAR_ を接頭辞として小文字化した環境変数に転記するようにしてください。
# Flatcar Container Linux について
Flatcar Container Linux に Ignition からデーモンをインストールする際はシェルスクリプトの利用は避け、 sysext を使用するようにしてください。
k3s の sysext の例:(バージョンは最新のものを用いること)
```
storage:
  files:
    - path: /etc/extensions/k3s.raw
      mode: 0644
      contents:
        source: "https://github.com/flatcar/sysext-bakery/releases/download/k3s-v1.36.2+k3s1/k3s-v1.36.2+k3s1-x86-64.raw"
systemd:
  units:
    # systemd-sysext (sysext イメージを起動時に有効化)
    - name: systemd-sysext.service
      enabled: true
```
Ignition に使用する butane は Jinja2 テンプレートを使用して生成してください。python でテンプレートをレンダリングするようにしてください。
Flatcar Container Linux の OS のアップデートについては FLUO を k3s にインストールして管理してください。
検証環境の Flatcar Container Linux では、常に最新版がインストールされるようにOS の自動アップデートを有効化してください。本番環境では、以下の通りとしてください。
- 安定性を重視して自動アップデートを無効化し、手動でアップデートを管理できるようにしてください
- kubectl の API からバージョンを指定してアップーデートスクリプトを起動できるようにしてください
- OSのアップデートがローリングアップデートとなるようにしてください
- OSのアップデートと同時に sysext でロードされたソフトウェアも更新されるようにしてください
# k3sのクラスタについて
インストール直後の起動時に、k3s のクラスタが正常に初期化されるようにしてください。
- 1台目はetcd を初期化して他のノードからの参加を待つようにしてください。
- 2台目以降は1台目のetcd に参加するようにしてください。
2回目以降の再起動時(etcd のファイルを確認して判定）には k3s はローカルの etcd にアクセスするようにしてください。
設定例：（あくまで例ですので、cluster-init, server 以外の k3s の設定の詳細は適宜調整してください。Jinja2のテンプレートです。）
```
storage:
  files:
    # ---------------------------------------------------------------
    # k3s 設定ファイル 1台目の場合は server_is_init が true となっており, 2台目以降の設定では init_ip には1台目のIPアドレスが設定されている
    # ---------------------------------------------------------------
{% if server_is_init %}
    - path: /etc/rancher/k3s/config.yaml
      mode: 0600
      contents:
        inline: |
          cluster-init: true
          token: "{{ cluster_token }}"
          tls-san:
            - "{{ hostname }}.{{ domain }}"
          advertise-address: "{{ internal_ip }}"
          node-ip: "{{ internal_ip }}"
          flannel-backend: "none"
          disable-network-policy: true
          disable-kube-proxy: true
          service-node-port-range: "80-32767"
          disable:
            - traefik
            - servicelb
          write-kubeconfig-mode: "0644"
{% else %}
    - path: /etc/rancher/k3s/config.yaml
      mode: 0600
      contents:
        inline: |
          server: "https://{{ init_ip }}:6443"
          token: "{{ cluster_token }}"
          tls-san:
            - "{{ hostname }}.{{ domain }}"
          advertise-address: "{{ internal_ip }}"
          node-ip: "{{ internal_ip }}"
          flannel-backend: "none"
          disable-network-policy: true
          disable-kube-proxy: true
          service-node-port-range: "80-32767"
          disable:
            - traefik
            - servicelb
          write-kubeconfig-mode: "0644"
{% endif %}

    # ---------------------------------------------------------------
    # k3s クラスター再参加チェックスクリプト
    # (再起動時にetcdデータが存在すれば接続先を localhost に切り替える)
    # ---------------------------------------------------------------
    - path: /opt/bin/k3s-check-join.sh
      mode: 0755
      contents:
        inline: |
          #!/bin/bash
          # すでにetcdのデータがあれば、接続先を localhost に書き換える
          if [ -d "/var/lib/rancher/k3s/server/db/etcd/member" ]; then
            echo "Already joined cluster. Pointing server to localhost."
            sed -i 's/^server:.*/server: "https:\/\/127.0.0.1:6443"/' /etc/rancher/k3s/config.yaml
          fi
systemd:
  units:
    # k3s サービス dropin
    # (起動前に config.yaml の接続先を最適化、停止前にノードを cordon)
    - name: k3s.service
      dropins:
        - name: 10-dynamic-server.conf
          contents: |
            [Service]
            # K3s が起動する直前にスクリプトを実行して config.yaml を最適化する
            ExecStartPre=/opt/bin/k3s-check-join.sh
```

## 稼働監視とログ保存について

稼働監視とログ保存のための vector / greptimedb / grafana を導入することで、障害検知、フォレンジックに利用する。

#### 解析と蓄積

vector でログとメトリックスを集めて稼働監視を行う。
- ログの解析のために vector, greptimeDB, grafana を導入する
- vector は containerd、k3sデーモンを含むOSレベルのログ、Tetragon のログ、各コンテナのログを収集する
- ログを出力するデーモン、コンテナはできる限り JSON フォーマットのログを出力するように設定する
- grafana のダッシュボードには各種ログを俯瞰できるものを掲載する
- grafana、Keycloak、Argo CD の admin パスワードは Kubernetes の `initial-admin-secret` としてランダム生成し、Codespaces Secrets に保存しない
- 各ワークロード固有のメトリックスやログの収集・解析・発報に関する vector, greptimedb, grafana の設定情報は Helmチャートの ConfigMap から収集され、コントローラによって動的に構成される

#### 可視化とアラート

grafana を用いて収集したログとメトリックスを可視化し、異常を検知した際にはアラートを発報する。
- grafana のダッシュボードには、各種ログやメトリックスを俯瞰できるパネルを配置する
- アラートは grafana のアラート機能を利用して設定し、異常が検知された場合には通知を行う
- 通知先は Slack やメールなど、運用チームが即座に対応できるチャネルを設定する
- アラートの閾値や条件は、運用状況に応じて適宜見直しを行う
- OSのリソース（CPU、メモリ、ディスク使用率など）も監視対象に含め、閾値を超えるとアラートを発報する


## Web UI

- コアフレームワーク・ビルドツール には React + TypeScript + Vite を使います。
- UI コンポーネントのスタイリングには shadcn/ui + Tailwind CSS を使用します。
- Vitest + React Testing Library を使用してテストを行います。

