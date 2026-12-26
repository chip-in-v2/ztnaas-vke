import { ShieldCheck } from "lucide-react";
import { useEffect, useState } from "react";
import { Dashboard } from "./pages/Dashboard";
import { Button, Field, Input } from "./components/ui";
import { accessToken, api, ApiError } from "./lib/api";
import { completeLogin, login, storedRealm } from "./lib/auth";
import type { Profile, Tenant } from "./types";

export function App() {
  const [loading, setLoading] = useState(true);
  const [profile, setProfile] = useState<Profile | null>(null);
  const [tenants, setTenants] = useState<Tenant[]>([]);
  const [error, setError] = useState("");
  const [realm, setRealm] = useState(storedRealm());

  async function loadSession() {
    const current = await api.me();
    const available = await api.tenants();
    setProfile(current);
    setTenants(available);
  }

  useEffect(() => {
    async function initialize() {
      try {
        if (window.location.pathname === "/callback") {
          await completeLogin(new URL(window.location.href));
        }
        if (accessToken()) {
          await loadSession();
        }
      } catch (cause) {
        setError(cause instanceof Error ? cause.message : "初期化に失敗しました");
      } finally {
        setLoading(false);
      }
    }
    void initialize();
  }, []);

  async function submitLogin() {
    setError("");
    try {
      await login(realm.trim() || "master");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "ログインを開始できませんでした");
    }
  }

  async function refreshTenants() {
    try {
      setTenants(await api.tenants());
    } catch (cause) {
      setError(cause instanceof ApiError ? cause.message : "更新に失敗しました");
    }
  }

  if (loading) {
    return <div className="grid min-h-screen place-items-center text-slate-400">読み込み中...</div>;
  }

  if (!profile) {
    return (
      <main className="grid min-h-screen place-items-center px-4">
        <div className="w-full max-w-md rounded-2xl border border-line bg-panel/90 p-8 shadow-glow">
          <div className="mb-8 flex items-center gap-3">
            <div className="grid h-12 w-12 place-items-center rounded-xl bg-accent text-ink">
              <ShieldCheck className="h-7 w-7" />
            </div>
            <div>
              <h1 className="text-xl font-semibold text-white">ZTNaaS Manager</h1>
              <p className="text-sm text-slate-400">Zero Trust Network as a Service</p>
            </div>
          </div>
          <Field label="Keycloak realm">
            <Input
              value={realm}
              onChange={(event) => setRealm(event.target.value)}
              placeholder="master / tenant name"
              onKeyDown={(event) => {
                if (event.key === "Enter") void submitLogin();
              }}
            />
          </Field>
          <p className="mt-3 text-xs leading-5 text-slate-500">
            初回登録・テナント作成は master、招待後の利用者はテナント名を入力します。
          </p>
          {error && <p className="mt-4 rounded-lg bg-rose-500/10 p-3 text-sm text-rose-300">{error}</p>}
          <Button className="mt-6 w-full" onClick={() => void submitLogin()}>
            Keycloak でログイン
          </Button>
        </div>
      </main>
    );
  }

  return (
    <Dashboard
      profile={profile}
      tenants={tenants}
      refreshTenants={refreshTenants}
      setTenants={setTenants}
    />
  );
}
