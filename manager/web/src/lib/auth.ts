import type { AuthConfig } from "../types";
import { trackPending } from "./pending";

const sessionKey = "ztnaas-auth-realm";

async function sha256Base64Url(value: string): Promise<string> {
  const bytes = new TextEncoder().encode(value);
  const digest = await crypto.subtle.digest("SHA-256", bytes);
  return btoa(String.fromCharCode(...new Uint8Array(digest)))
    .replaceAll("+", "-")
    .replaceAll("/", "_")
    .replace(/=+$/, "");
}

function randomUrlSafe(length = 48): string {
  const bytes = crypto.getRandomValues(new Uint8Array(length));
  return Array.from(bytes, (byte) => byte.toString(16).padStart(2, "0")).join("");
}

export async function authConfig(): Promise<AuthConfig> {
  return trackPending((async () => {
    const response = await fetch("/api/v1/config");
    if (!response.ok) throw new Error("認証設定を取得できませんでした");
    return response.json();
  })());
}

export function storedRealm(): string {
  return sessionStorage.getItem(sessionKey) ?? "master";
}

export async function login(realm: string): Promise<void> {
  const config = await authConfig();
  const verifier = randomUrlSafe();
  const state = randomUrlSafe(24);
  sessionStorage.setItem("ztnaas-pkce-verifier", verifier);
  sessionStorage.setItem("ztnaas-oauth-state", state);
  sessionStorage.setItem(sessionKey, realm);
  const challenge = await sha256Base64Url(verifier);
  const params = new URLSearchParams({
    client_id: config.client_id,
    response_type: "code",
    scope: "openid profile email",
    redirect_uri: config.redirect_uri,
    state,
    code_challenge: challenge,
    code_challenge_method: "S256",
  });
  window.location.assign(
    `${config.keycloak_url}/realms/${encodeURIComponent(realm)}/protocol/openid-connect/auth?${params}`,
  );
}

export async function completeLogin(url: URL): Promise<boolean> {
  const code = url.searchParams.get("code");
  if (!code) return false;
  const config = await authConfig();
  const state = sessionStorage.getItem("ztnaas-oauth-state");
  if (!url.searchParams.get("state") || url.searchParams.get("state") !== state) {
    throw new Error("認証応答の状態が一致しません");
  }
  const verifier = sessionStorage.getItem("ztnaas-pkce-verifier");
  if (!verifier) throw new Error("認証セッションが見つかりません");
  const realm = storedRealm();
  const body = await trackPending((async () => {
    const response = await fetch(
      `${config.keycloak_url}/realms/${encodeURIComponent(realm)}/protocol/openid-connect/token`,
      {
        method: "POST",
        headers: { "Content-Type": "application/x-www-form-urlencoded" },
        body: new URLSearchParams({
          grant_type: "authorization_code",
          client_id: config.client_id,
          code,
          redirect_uri: config.redirect_uri,
          code_verifier: verifier,
        }),
      },
    );
    const responseBody = await response.json();
    if (!response.ok) {
      throw new Error(responseBody.error_description ?? "ログインできませんでした");
    }
    return responseBody;
  })());
  sessionStorage.setItem("ztnaas-access-token", body.access_token);
  sessionStorage.setItem("ztnaas-refresh-token", body.refresh_token ?? "");
  sessionStorage.setItem("ztnaas-id-token", body.id_token ?? "");
  sessionStorage.setItem("ztnaas-expires-at", String(Date.now() + body.expires_in * 1000));
  sessionStorage.removeItem("ztnaas-pkce-verifier");
  sessionStorage.removeItem("ztnaas-oauth-state");
  history.replaceState({}, "", "/");
  return true;
}

export async function logout(): Promise<void> {
  const config = await authConfig().catch(() => null);
  const realm = storedRealm();
  const idToken = sessionStorage.getItem("ztnaas-id-token");
  sessionStorage.removeItem("ztnaas-access-token");
  sessionStorage.removeItem("ztnaas-refresh-token");
  sessionStorage.removeItem("ztnaas-id-token");
  sessionStorage.removeItem("ztnaas-expires-at");
  if (config) {
    const params = new URLSearchParams({
      client_id: config.client_id,
      post_logout_redirect_uri: config.redirect_uri.replace("/callback", "/"),
      ...(idToken ? { id_token_hint: idToken } : {}),
    });
    window.location.assign(
      `${config.keycloak_url}/realms/${encodeURIComponent(realm)}/protocol/openid-connect/logout?${params}`,
    );
  } else {
    window.location.assign("/");
  }
}
