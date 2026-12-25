# AWS SSM Agent の導入

AWS SSM Agent を導入する。現在はパケットフィルタに Codesapces の IPアドレスを送信元として SSH の接続を許可しているが、これを廃止して SSM Agent 経由の接続に変更する。また、 k3s API への接続を SSH トンネルによって行っているがこれも SSM Agent 経由での接続に変更する

## AWS へのアクセス

Terraform から SSM Agent のアクティベーションコードを発行するためには、 AmazonSSMFullAccess ポリシーが許可された状態でアクセスする必要があります。
このため、Codespaces 用の IAMユーザのアクセスキーで AssumeRole する方式を取ります。

### 1. アクセスキーの発行

Codespaces 用の IAMユーザを作成し、そのユーザのアクセスキーを発行します。

1. AWSコンソールでIAM > IAM ユーザーの画面から「ユーザの作成」をクリック
2. ユーザ名に `codespace-access` を入力して、「次へ」をクリック
3. 「許可の設定」で「次へ」をクリック
4. 「確認して作成」で「ユーザの作成」をクリック
5. IAMユーザの検索に`codespace-access`を入力し、表示された`codespace-access` をクリック
6. ARNの値をロールの作成の手順のために控えておく
7. 「セキュリティ認証情報」タブを開き、「アクセスキーを作成」をクリック
8. 「コマンドラインインターフェイス (CLI)」を選択し、「上記のレコメンデーションを理解し、アクセスキーを作成します。」をチェックして「次へ」をクリック
9. 「アクセスキーを作成」をクリック
10. 「アクセスキー」、「シークレットアクセスキー」について、コピーアイコンで値をコピーし、GitHub のリポジトリ設定のために控えておく
11. 「完了」をクリック
12. `codespace-access` の「セキュリティ認証情報」タブで「MFA デバイスの割り当て」を選択
13. デバイス名に `codespace-access`、MFA デバイスに「認証アプリケーション」を選択
14. 表示された QR コードを認証アプリに登録し、連続する2つのMFAコードを入力
15. デバイスのARN (`arn:aws:iam::<ACCOUNT_ID>:mfa/codespace-access`) を `AWS_MFA_SERIAL` として控えておく

### 2. IAM ユーザーへの AssumeRole 権限の追加

1. IAM > ユーザー > `codespace-access` > 「許可」タブを開く
2. 「許可を追加」 > 「インラインポリシーを作成」を選択
3. 「JSON」で次のポリシーを作成し、`<ACCOUNT_ID>` をアカウントIDに置き換える

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Action": "sts:AssumeRole",
      "Resource": "arn:aws:iam::<ACCOUNT_ID>:role/SSMAgentProvisioner"
    }
  ]
}
```

4. ポリシー名に `AssumeSSMAgentProvisioner` を入力して作成する

ロールの信頼ポリシーだけでなく、このIAMユーザー側の権限も必要です。

### 3. プロビジョニング用ポリシーの追加

1. AWSコンソールでIAM > ポリシーの画面から「ポリシーの作成」をクリック
2. 「ポリシーエディタ」で「JSON」をクリックして、内容を以下の JSON に入れ替え

```json
{
    "Version": "2012-10-17",
    "Statement": [
        {
            "Sid": "VisualEditor0",
            "Effect": "Allow",
            "Action": [
                "iam:GetRole",
                "iam:ListRoleTags",
                "iam:RemoveRoleFromInstanceProfile",
                "iam:UpdateRoleDescription",
                "iam:DeletePolicy",
                "iam:CreateRole",
                "iam:DeleteRole",
                "iam:AttachRolePolicy",
                "iam:AddRoleToInstanceProfile",
                "iam:CreatePolicy",
                "iam:ListInstanceProfilesForRole",
                "iam:GetServiceLinkedRoleDeletionStatus",
                "iam:PassRole",
                "iam:CreateServiceLinkedRole",
                "iam:DetachRolePolicy",
                "iam:ListAttachedRolePolicies",
                "iam:UpdateRole",
                "iam:DeleteServiceLinkedRole",
                "iam:ListRolePolicies",
                "iam:GetRolePolicy"
            ],
            "Resource": [
                "arn:aws:iam::878518084785:policy/*",
                "arn:aws:iam::878518084785:role/*",
                "arn:aws:iam::878518084785:instance-profile/*"
            ]
        },
        {
            "Sid": "VisualEditor1",
            "Effect": "Allow",
            "Action": "iam:ListRoles",
            "Resource": "*"
        }
    ]
}
```

3. 「ポリシー名」に`IAMRoleFullAccess`を入力し、「ポリシーを作成」をクリック

### 4. ロールの作成

Codespaces からアクセスするときに使用するロールを作成します。
1. AWSコンソールでIAM > ロールの画面から「ロールを作成」をクリック
2. 「信頼されたエンティティタイプ」で「カスタム信頼ポリシー」を選択し、次の信頼ポリシーを設定する。`<ACCOUNT_ID>` はAWSアカウントIDに置き換える

```json
{
  "Version": "2012-10-17",
  "Statement": [
    {
      "Effect": "Allow",
      "Principal": {
        "AWS": "arn:aws:iam::<ACCOUNT_ID>:user/codespace-access"
      },
      "Action": "sts:AssumeRole",
      "Condition": {
        "Bool": {
          "aws:MultiFactorAuthPresent": "true"
        }
      }
    }
  ]
}
```

3. 「許可ポリシー」の検索に`AmazonSSMFullAccess`を入力し、表示された`AmazonSSMFullAccess`のチェックボックスをチェック
4. 「許可ポリシー」の検索に`IAMRoleFullAccess`を入力し、表示された`IAMRoleFullAccess`のチェックボックスをチェックして、「次へ」をクリック
5. 「ロール名」に`SSMAgentProvisioner`を入力し、「ロールを作成」をクリック
6. ロールの検索に`SSMAgentProvisioner`を入力し、表示された`SSMAgentProvisioner` をクリック
7. ARNの値をGithub のリポジトリ設定のために控えておく

### 5. GitHub Codespaces Secrets の設定

GitHub リポジトリの **Settings > Secrets and variables > Codespaces** に、上記 IAM ユーザーのアクセスキー、引き受けるロール ARN、MFA デバイス ARN を登録します。

* **`AWS_ACCESS_KEY_ID`**: （IAM ユーザーのアクセスキー）
* **`AWS_SECRET_ACCESS_KEY`**: （IAM ユーザーのシークレット）
* **`AWS_ROLE_ARN`**: `arn:aws:iam::123456789012:role/SSMAgentProvisioner`
* **`AWS_MFA_SERIAL`**: `arn:aws:iam::123456789012:mfa/codespace-access`
* **`AWS_REGION`**: `ap-northeast-1`

`AWS_ROLE_ARN` には `...:role/...` の ARN を設定します。`...:user/codespace-access` は IAM ユーザーの ARN であり、ロールとして引き受けられません。今回のエラーは、この値にユーザーARNが設定されていたため発生しています。

ワンタイムMFAコードは有効期間が短いため、GitHub Secretsには登録しません。

### 6. Codespaces での実行方法

`deploy.py`、`destroy.py`、`connect-ports.py`、`install-infra-apps.py` は実行時に `AWS MFA one-time code:` と表示します。認証アプリの現在の6桁コードを入力してください。コードはログに表示されず、`AssumeRole` のMFA検証後に取得した一時認証情報だけを Terraform と AWS CLI に渡します。

```bash
./scripts/deploy.py
```

手動でAWS CLIの一時認証情報が必要な場合は、次のようにMFAコードを非表示で入力します。

```bash
read -rsp 'AWS MFA one-time code: ' AWS_MFA_TOKEN
echo
eval "$(aws sts assume-role \
  --role-arn "$AWS_ROLE_ARN" \
  --role-session-name "codespaces-session" \
  --serial-number "$AWS_MFA_SERIAL" \
  --token-code "$AWS_MFA_TOKEN" \
  --duration-seconds 3600 \
  --query 'Credentials.[AccessKeyId,SecretAccessKey,SessionToken]' \
  --output text |
  awk '{print "export AWS_ACCESS_KEY_ID="$1"\nexport AWS_SECRET_ACCESS_KEY="$2"\nexport AWS_SESSION_TOKEN="$3}')"
unset AWS_MFA_TOKEN
```

## SSMエージェントのインストール

Flatcar Container Linux に sysext でインストールする。 ssm-agent の sysext には bhttps://github.com/ops-frontier/ssm-agent-sysext でリリースされているものを使用する。 Butane YAML ファイルのサンプルを示す。 amazon-ssm-agent を動作させるには最初にアクティベーションコードで登録する必要がある。この登録処理は ssm-register.service によって実行する。

```yaml
variant: flatcar
version: 1.1.0
storage:
  files:
    # 1. sysext イメージのダウンロード
    - path: /etc/extensions/amazon-ssm-agent.raw
      mode: 0644
      contents:
        source: https://github.com/ops-frontier/ssm-agent-sysext/releases/download/latest/amazon-ssm-agent.raw

    # 2. 登録用のアクティベーションコード、リージョンなどをホスト側に配置
    - path: /etc/amazon/ssm/ssm-activation.env
      mode: 0600
      contents:
        inline: |
          SSM_ACTIVATION_CODE=アクティベーションコード
          SSM_ACTIVATION_ID=アクティベーションID
          AWS_REGION=AWSリージョン

  links:
    # 3. sysext 側のサービスを multi-user.target で起動させるシンボリックリンク
    #    ssm-register.service, amazon-ssm-agent.service は sysext イメージ内にあるため Ignition 処理時点では
    #    まだ存在しない。enabled: true は unit ファイルを参照するためエラーになる
    #    可能性があるので、links で直接シンボリックリンクを作成する。
    - path: /etc/systemd/system/multi-user.target.wants/ssm-register.service
      target: /usr/lib/systemd/system/ssm-register.service
      hard: false
    - path: /etc/systemd/system/multi-user.target.wants/amazon-ssm-agent.service
      target: /usr/lib/systemd/system/amazon-ssm-agent.service
      hard: false

systemd:
  units:
    # systemd-sysext自体の有効化
    - name: systemd-sysext.service
      enabled: true
```

# クライアント側からの接続

次のスクリプトでMFA付きAssumeRoleを実行し、SSMポート転送を開始します。

```bash
./scripts/connect-ports.py
```

トンネル経由でサーバの k3s API に接続できることを確認します。

```bash
./scripts/install-infra-apps.py
kubectl get pods --namespace argocd
```