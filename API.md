# ZTNaaS SPN Manager API

## 概要

SPN Manager API は、テナント、ユーザ、サービス、Provider、Consumer、BFF を
管理する REST API です。Manager は Keycloak、SPN Inventory、PostgreSQL、
step-ca、cert-manager、Cloudflare を統合します。

ベース URL:

```text
https://spn-manager.master-on.${ZONE}
```

API バージョン:

```text
/api/v1
```

OpenAPI 3.1:

- JSON: `GET /openapi.json`
- Swagger UI: `GET /docs`
- ReDoc: `GET /redoc`

## 認証と権限

API を呼び出す場合、Keycloak のアクセス・トークンを付けます。

```http
Authorization: Bearer <access-token>
```

Manager は次を検証します。

- JWT 署名
- audience: `OIDC_AUDIENCE`（既定値 `ztnaas-manager`）
- issuer が同じ Keycloak 配備の `/realms/{realm}`
- tenant realm に対応する JWKS

`master` realm のユーザは自分が作成したテナントを管理できます。
tenant realm のユーザは、その realm と同名のテナントだけにアクセスできます。

| Role | 権限 |
| --- | --- |
| `TenantOwner` | 全テナント管理操作、ユーザ招待、ユーザ管理 |
| `TenantManager` | サービス、Provider、Consumer、BFF、ユーザ状態の管理 |
| `TenantUser` | 自テナントの一覧参照とプロフィール削除 |

## 共通レスポンス

### エラー

エラーは FastAPI の `detail` 形式です。

```json
{
  "detail": "Tenant not found"
}
```

主なステータス:

| Status | 意味 |
| --- | --- |
| 200 | 取得・更新成功 |
| 201 | 作成成功 |
| 202 | 招待などの非同期処理を受理 |
| 204 | 削除成功。レスポンスボディなし |
| 401 | Bearer token がない、期限切れ、署名または issuer が不正 |
| 403 | Role または tenant が不十分 |
| 404 | リソースが見つからない |
| 409/422 | 名前の重複、バリデーション違反、禁止名 |
| 500 | Inventory、Keycloak など外部システムとの通信失敗 |

## 公開エンドポイント

### `GET /healthz`

プロセスと HTTP ルーティングのヘルスチェックです。

```json
{
  "status": "ok"
}
```

### `GET /api/v1/config`

Web ダッシュボード用の公開 OIDC 設定です。呼び出し時に `master` realm の
公開 Manager client が存在しなければ作成します。

```json
{
  "keycloak_url": "/auth",
  "client_id": "ztnaas-manager",
  "master_realm": "master",
  "redirect_uri": "https://spn-manager.master-on.example.com/callback"
}
```

Web UI は OAuth 2.0 Authorization Code + PKCE（S256）を利用します。

## プロフィール

### `GET /api/v1/me`

現在のアクセストークンに含まれるユーザ情報を返します。

```json
{
  "subject": "keycloak-subject",
  "name": "Example User",
  "email": "user@example.com",
  "gravatar_url": "https://www.gravatar.com/avatar/<normalized-email-sha256>?s=64&d=404",
  "roles": ["TenantOwner"],
  "realm": "acme"
}
```

`gravatar_url` はメールアドレスをtrim・小文字化した値のSHA-256から生成します。
メールアドレスをGravatarへ直接送信せず、画像が未登録の場合や取得失敗時はWeb UIが
ユーザ名のイニシャルを表示します。

### `DELETE /api/v1/profile`

現在の issuer realm から自身の Keycloak ユーザを削除します。
主にテナントと結びつかない orphan ユーザ向けです。

## テナント

### `GET /api/v1/tenants`

アクセス可能なテナントを返します。

### `POST /api/v1/tenants`

同名の Keycloak realm と SPN Inventory realm を作成します。

```json
{
  "name": "acme",
  "title": "Acme"
}
```

制約:

- `name`: 1〜63 文字
- 小文字英数字とハイフン
- 先頭・末尾はハイフン不可
- `master` は予約名

レスポンス: `201 Tenant`

```json
{
  "name": "acme",
  "title": "Acme",
  "owner_subject": "keycloak-subject",
  "keycloak_realm": "acme",
  "created_at": "2026-12-25T12:00:00Z"
}
```

### `DELETE /api/v1/tenants/{tenant_name}`

Inventory realm、Keycloak realm、配下の Manager DB データを削除します。

## サービス

### `GET /api/v1/tenants/{tenant_name}/services`

サービス一覧です。

### `POST /api/v1/tenants/{tenant_name}/services`

```json
{
  "name": "www",
  "title": "Web service",
  "description": "Internal website",
  "hub": "hub1"
}
```

`201 Service` を返します。

### `PUT /api/v1/tenants/{tenant_name}/services/{service_id}`

```json
{
  "title": "Updated title",
  "description": null
}
```

サービス名と Hub は変更できません。

### `DELETE /api/v1/tenants/{tenant_name}/services/{service_id}`

Inventory Service と Manager DB の Service、Provider、Consumer を削除します。

`Service`:

```json
{
  "id": 1,
  "name": "www",
  "title": "Web service",
  "description": "Internal website",
  "hub": "hub1"
}
```

## Provider と Consumer

同じインターフェースを `{endpoint_type}` に使います。

- `providers`
- `consumers`

### `GET /api/v1/tenants/{tenant_name}/services/{service_id}/{endpoint_type}`

`Endpoint[]` を返します。

```json
{
  "id": 10,
  "name": "www-primary",
  "common_name": "provider-www.clients.example.com",
  "status": "active",
  "created_at": "2026-12-25T12:00:00Z"
}
```

`status`:

- `active`
- `revoked`

### `POST /api/v1/tenants/{tenant_name}/services/{service_id}/{endpoint_type}`

```json
{
  "name": "www-primary",
  "common_name": "provider-www.clients.example.com"
}
```

Manager は 5 分有効な step-ca JWK JWT を返します。

```json
{
  "token": "<one-time-jwt>",
  "expires_in_seconds": 300,
  "ca_url": "https://ca.example.com",
  "root_ca_fingerprint": "<sha256-fingerprint>"
}
```

JWT は登録後に一度しか表示されないため、クライアントは直ちに `step ca
certificate` へ渡す必要があります。Manager は暗号化された JWK private key を
step-ca から実行時に取得し、秘密鍵ファイルを永続保存しません。

### `DELETE /api/v1/tenants/{tenant_name}/services/{service_id}/{endpoint_type}/{endpoint_id}`

Endpoint を `revoked` にし、Inventory Service の active CN 一覧から外します。

## ユーザ

### `GET /api/v1/tenants/{tenant_name}/users`

tenant realm の Keycloak user 一覧を返します。

### `POST /api/v1/tenants/{tenant_name}/users/invite`

TenantOwner のみ実行できます。

```json
{
  "email": "user@example.com",
  "first_name": "Taro",
  "last_name": "Yamada",
  "role": "TenantUser",
  "redirect_uri": "https://spn-manager.master-on.example.com/"
}
```

Role は `TenantOwner`、`TenantManager`、`TenantUser` のいずれかです。
Keycloak はメール検証と WebAuthn 登録を required action として送信します。
メールアドレスがKeycloakのユーザIDになります。レスポンスは
`202 {"status":"invitation-sent"}` です。

### `PATCH /api/v1/tenants/{tenant_name}/users/{user_id}`

```json
{
  "enabled": false
}
```

### `DELETE /api/v1/tenants/{tenant_name}/users/me`

tenant realm から現在のユーザを削除します。

### `DELETE /api/v1/tenants/{tenant_name}/users/{user_id}`

指定ユーザを削除します。

## BFF

BFF は SPN Consumer Agent と SPN Gateway の routing を作成し、対象 Service への
HTTPS 入口を公開します。

### `GET /api/v1/tenants/{tenant_name}/bffs`

### `POST /api/v1/tenants/{tenant_name}/bffs`

```json
{
  "name": "admin",
  "service_id": 1,
  "common_name": "admin.clients.example.com",
  "use_keycloak": true
}
```

作成時の副作用:

1. Cloudflare CNAME:
   `admin.acme-on.example.com -> spn-manager.master-on.example.com`
2. staging の step-ca、production の Let's Encrypt による server Certificate
3. step-ca による SPN Consumer client Certificate
4. SPN Consumer Agent Deployment と Service
5. Inventory VirtualHost と RoutingChain
6. `use_keycloak=true` の場合は tenant realm の confidential OIDC client
7. Manager PostgreSQL の BFF レコードと Consumer レコード

`201 Bff`:

```json
{
  "id": 1,
  "name": "admin",
  "hostname": "admin.acme-on.example.com",
  "upstream": "http://spn-bff-admin.spn.svc.cluster.local:9090",
  "keycloak_client_id": "ztnaas-bff-admin"
}
```

### `PUT /api/v1/tenants/{tenant_name}/bffs/{bff_id}`

`POST` と同じ入力形式です。`name` は変更できません。Service や Common Name、
Keycloak 認証設定を変更し、Inventory route と Consumer を再構成します。

### `DELETE /api/v1/tenants/{tenant_name}/bffs/{bff_id}`

Inventory route、Keycloak client、Consumer Deployment/Service、client/server
Certificate、Cloudflare DNS、Consumer レコード、BFF レコードを削除します。

## OpenAPI の再生成

FastAPI のスキーマが正規の機械可読仕様です。ローカルサーバ起動後に次で
保存できます。

```bash
curl http://localhost:8080/openapi.json > openapi.json
```

スキーマ生成をコード内で確認する場合:

```bash
.venv/bin/python -c 'from manager.app.main import app; import json; print(json.dumps(app.openapi(), indent=2))'
```

