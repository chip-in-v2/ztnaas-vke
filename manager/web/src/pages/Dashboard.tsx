import {
  Boxes,
  ChevronLeft,
  ChevronRight,
  Copy,
  LayoutDashboard,
  LogOut,
  Menu,
  Network,
  Plus,
  RefreshCw,
  Route,
  Server,
  ShieldCheck,
  Trash2,
  UserCog,
  Users,
} from "lucide-react";
import { useEffect, useMemo, useState, type FormEvent, type ReactNode } from "react";
import { Button, Card, Field, Input, Modal, Select } from "../components/ui";
import { api } from "../lib/api";
import { logout } from "../lib/auth";
import { initials } from "../lib/utils";
import type {
  Bff,
  CertificateToken,
  Endpoint,
  KeycloakUser,
  Profile,
  Service,
  Tenant,
} from "../types";

type Page = "overview" | "tenants" | "services" | "bffs" | "users";

export function Dashboard({
  profile,
  tenants,
  refreshTenants,
  setTenants,
}: {
  profile: Profile;
  tenants: Tenant[];
  refreshTenants: () => Promise<void>;
  setTenants: (tenants: Tenant[]) => void;
}) {
  const [collapsed, setCollapsed] = useState(false);
  const [page, setPage] = useState<Page>("overview");
  const [selectedTenant, setSelectedTenant] = useState(tenants[0]?.name ?? "");
  const [services, setServices] = useState<Service[]>([]);
  const [bffs, setBffs] = useState<Bff[]>([]);
  const [users, setUsers] = useState<KeycloakUser[]>([]);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const selected = tenants.find((tenant) => tenant.name === selectedTenant);
  const masterOwner = profile.realm === "master" && selected?.owner_subject === profile.subject;
  const canManage =
    masterOwner ||
    profile.roles.some((role) => role === "TenantOwner" || role === "TenantManager");
  const isOwner = masterOwner || profile.roles.includes("TenantOwner");

  useEffect(() => {
    if (!selectedTenant && tenants.length) setSelectedTenant(tenants[0].name);
  }, [tenants, selectedTenant]);

  async function refreshTenantData() {
    if (!selectedTenant) {
      setServices([]);
      setBffs([]);
      setUsers([]);
      return;
    }
    setBusy(true);
    setError("");
    try {
      const [nextServices, nextBffs, nextUsers] = await Promise.all([
        api.services(selectedTenant),
        api.bffs(selectedTenant),
        api.users(selectedTenant),
      ]);
      setServices(nextServices);
      setBffs(nextBffs);
      setUsers(nextUsers);
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "データを取得できませんでした");
    } finally {
      setBusy(false);
    }
  }

  useEffect(() => {
    void refreshTenantData();
  }, [selectedTenant]);

  const navigation: { id: Page; label: string; icon: typeof LayoutDashboard }[] = [
    { id: "overview", label: "概要", icon: LayoutDashboard },
    { id: "tenants", label: "テナント", icon: Boxes },
    { id: "services", label: "サービス", icon: Network },
    { id: "bffs", label: "BFF", icon: Route },
    { id: "users", label: "ユーザ", icon: Users },
  ];

  return (
    <div className="min-h-screen">
      <header className="sticky top-0 z-30 flex h-16 items-center justify-between border-b border-line bg-ink/90 px-4 backdrop-blur">
        <div className="flex items-center gap-3">
          <Button variant="ghost" onClick={() => setCollapsed((value) => !value)} aria-label="サイドバー切替">
            <Menu className="h-5 w-5" />
          </Button>
          <div className="grid h-9 w-9 place-items-center rounded-lg bg-gradient-to-br from-accent to-mint text-sm font-black text-ink">
            ZT
          </div>
          <span className="hidden font-semibold tracking-wide text-white sm:block">ZTNaaS Manager</span>
        </div>
        <details className="group relative">
          <summary className="flex cursor-pointer list-none items-center gap-3 rounded-lg px-3 py-2 hover:bg-slate-900">
            <ProfileAvatar profile={profile} />
            <span className="hidden text-sm text-slate-200 sm:block">{profile.name}</span>
          </summary>
          <div className="absolute right-0 mt-2 w-56 rounded-xl border border-line bg-panel p-2 shadow-2xl">
            <a
              href={`/auth/realms/${encodeURIComponent(profile.realm)}/account`}
              className="flex items-center gap-2 rounded-lg px-3 py-2 text-sm text-slate-300 hover:bg-slate-800"
            >
              <UserCog className="h-4 w-4" /> プロフィール
            </a>
            <button
              className="flex w-full items-center gap-2 rounded-lg px-3 py-2 text-sm text-slate-300 hover:bg-slate-800"
              onClick={() => void logout()}
            >
              <LogOut className="h-4 w-4" /> ログアウト
            </button>
          </div>
        </details>
      </header>

      <div className="flex">
        <aside className={collapsed ? "w-16 border-r border-line py-4" : "w-60 shrink-0 border-r border-line p-4"}>
          <nav className="space-y-1">
            {navigation.map((item) => (
              <button
                key={item.id}
                title={collapsed ? item.label : undefined}
                onClick={() => setPage(item.id)}
                className={`flex w-full items-center gap-3 rounded-lg px-3 py-2.5 text-sm ${
                  page === item.id ? "bg-accent/15 text-accent" : "text-slate-400 hover:bg-slate-900 hover:text-white"
                }`}
              >
                <item.icon className="h-4 w-4 shrink-0" />
                {!collapsed && item.label}
              </button>
            ))}
          </nav>
          <button
            className="mt-8 flex w-full items-center justify-center rounded-lg p-2 text-slate-500 hover:bg-slate-900 hover:text-white"
            onClick={() => setCollapsed((value) => !value)}
            aria-label={collapsed ? "サイドバーを展開" : "サイドバーを折りたたむ"}
          >
            {collapsed ? <ChevronRight className="h-4 w-4" /> : <ChevronLeft className="h-4 w-4" />}
          </button>
        </aside>

        <main className="min-w-0 flex-1 p-5 md:p-8">
          {error && <div className="mb-5 rounded-lg border border-rose-500/30 bg-rose-500/10 p-3 text-sm text-rose-200">{error}</div>}
          {tenants.length > 0 && (
            <div className="mb-6 flex flex-wrap items-center gap-3">
              <label className="text-sm text-slate-400">対象テナント</label>
              <Select className="w-56" value={selectedTenant} onChange={(event) => setSelectedTenant(event.target.value)}>
                {tenants.map((tenant) => <option key={tenant.name} value={tenant.name}>{tenant.title} ({tenant.name})</option>)}
              </Select>
              <Button variant="ghost" onClick={() => void refreshTenantData()} disabled={busy}>
                <RefreshCw className={`h-4 w-4 ${busy ? "animate-spin" : ""}`} /> 更新
              </Button>
            </div>
          )}

          {page === "overview" && (
            <Overview
              profile={profile}
              tenant={tenants.find((item) => item.name === selectedTenant)}
              services={services}
              bffs={bffs}
              users={users}
              onNavigate={setPage}
            />
          )}
          {page === "tenants" && (
            <TenantsPage
              tenants={tenants}
              canCreate={profile.realm === "master"}
              setSelectedTenant={setSelectedTenant}
              setTenants={setTenants}
              refreshTenants={refreshTenants}
            />
          )}
          {page === "services" && (
            <ServicesPage
              tenant={selectedTenant}
              services={services}
              canManage={canManage}
              refresh={refreshTenantData}
            />
          )}
          {page === "bffs" && (
            <BffsPage
              tenant={selectedTenant}
              services={services}
              bffs={bffs}
              canManage={canManage}
              refresh={refreshTenantData}
            />
          )}
          {page === "users" && (
            <UsersPage
              tenant={selectedTenant}
              users={users}
              isOwner={isOwner}
              canManage={canManage}
              refresh={refreshTenantData}
              noTenant={tenants.length === 0}
            />
          )}
        </main>
      </div>
    </div>
  );
}

export function ProfileAvatar({ profile }: { profile: Profile }) {
  const [imageFailed, setImageFailed] = useState(false);
  const showGravatar = Boolean(profile.gravatar_url) && !imageFailed;

  return (
    <span className="relative grid h-8 w-8 place-items-center overflow-hidden rounded-full bg-sky-500/20 text-xs font-semibold text-sky-300">
      <span aria-hidden={showGravatar}>{initials(profile.name)}</span>
      {showGravatar && (
        <img
          src={profile.gravatar_url ?? undefined}
          alt={`${profile.name}のGravatar`}
          className="absolute inset-0 h-full w-full object-cover"
          referrerPolicy="no-referrer"
          onError={() => setImageFailed(true)}
        />
      )}
    </span>
  );
}

function PageHeader({ title, description, action }: { title: string; description: string; action?: ReactNode }) {
  return (
    <div className="mb-6 flex flex-wrap items-start justify-between gap-4">
      <div>
        <h1 className="text-2xl font-semibold text-white">{title}</h1>
        <p className="mt-1 text-sm text-slate-400">{description}</p>
      </div>
      {action}
    </div>
  );
}

function Empty({ tenant }: { tenant?: string }) {
  return <div className="rounded-xl border border-dashed border-line p-10 text-center text-sm text-slate-500">{tenant ? "登録データはありません。" : "操作するテナントを選択してください。"}</div>;
}

function Overview({
  profile,
  tenant,
  services,
  bffs,
  users,
  onNavigate,
}: {
  profile: Profile;
  tenant?: Tenant;
  services: Service[];
  bffs: Bff[];
  users: KeycloakUser[];
  onNavigate: (page: Page) => void;
}) {
  return (
    <>
      <PageHeader title={`ようこそ、${profile.name}`} description={tenant ? `${tenant.title} の運用状況です。` : "まずはテナントを作成してください。"} />
      {tenant ? (
        <div className="grid gap-4 md:grid-cols-3">
          <Summary icon={<Network />} title="サービス" value={services.length} onClick={() => onNavigate("services")} />
          <Summary icon={<Route />} title="BFF" value={bffs.length} onClick={() => onNavigate("bffs")} />
          <Summary icon={<Users />} title="ユーザ" value={users.length} onClick={() => onNavigate("users")} />
        </div>
      ) : (
        <Card className="flex flex-col items-center py-12 text-center">
          <ShieldCheck className="mb-4 h-10 w-10 text-accent" />
          <h2 className="text-lg font-semibold text-white">テナントを作成</h2>
          <p className="mt-2 max-w-md text-sm text-slate-400">master realm で登録した場合、ダッシュボードから最初のテナントを作成できます。</p>
          <Button className="mt-6" onClick={() => onNavigate("tenants")}><Plus className="h-4 w-4" /> テナント作成へ</Button>
        </Card>
      )}
    </>
  );
}

function Summary({ icon, title, value, onClick }: { icon: ReactNode; title: string; value: number; onClick: () => void }) {
  return (
    <button onClick={onClick} className="text-left">
      <Card className="flex items-center justify-between transition hover:border-accent/40">
        <div>
          <p className="text-sm text-slate-400">{title}</p>
          <p className="mt-2 text-3xl font-semibold text-white">{value}</p>
        </div>
        <div className="rounded-xl bg-accent/10 p-3 text-accent">{icon}</div>
      </Card>
    </button>
  );
}

function TenantsPage({
  tenants,
  canCreate,
  setSelectedTenant,
  setTenants,
  refreshTenants,
}: {
  tenants: Tenant[];
  canCreate: boolean;
  setSelectedTenant: (tenant: string) => void;
  setTenants: (tenants: Tenant[]) => void;
  refreshTenants: () => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [name, setName] = useState("");
  const [title, setTitle] = useState("");
  const [error, setError] = useState("");

  async function submit(event: FormEvent) {
    event.preventDefault();
    try {
      const tenant = await api.createTenant({ name, title });
      setTenants([...tenants, tenant]);
      setSelectedTenant(tenant.name);
      setOpen(false);
      setName("");
      setTitle("");
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "作成できませんでした");
    }
  }

  async function remove(tenant: Tenant) {
    if (!window.confirm(`${tenant.title} を削除しますか？この操作は元に戻せません。`)) return;
    await api.deleteTenant(tenant.name);
    await refreshTenants();
  }

  return (
    <>
      <PageHeader
        title="テナント"
        description="Keycloak realm、SPN Inventory、サービスをまとめて管理します。"
        action={canCreate ? <Button onClick={() => setOpen(true)}><Plus className="h-4 w-4" /> 新規作成</Button> : undefined}
      />
      <div className="grid gap-4 md:grid-cols-2">
        {tenants.map((tenant) => (
          <Card key={tenant.name}>
            <div className="flex items-start justify-between">
              <div>
                <h2 className="font-semibold text-white">{tenant.title}</h2>
                <p className="mt-1 font-mono text-xs text-slate-500">{tenant.name}</p>
              </div>
              <Button variant="ghost" onClick={() => setSelectedTenant(tenant.name)}><Server className="h-4 w-4" /> 選択</Button>
            </div>
            <div className="mt-5 flex justify-end">
              <Button variant="danger" onClick={() => void remove(tenant)}><Trash2 className="h-4 w-4" /> 削除</Button>
            </div>
          </Card>
        ))}
      </div>
      {!tenants.length && <Empty />}
      <Modal open={open} onOpenChange={setOpen} title="テナントの新規作成">
        <form className="space-y-4" onSubmit={submit}>
          <Field label="テナント名"><Input value={name} onChange={(event) => setName(event.target.value)} required pattern="[a-z0-9](?:[-a-z0-9]*[a-z0-9])?" /></Field>
          <Field label="表示名"><Input value={title} onChange={(event) => setTitle(event.target.value)} required /></Field>
          {error && <p className="text-sm text-rose-300">{error}</p>}
          <Button className="w-full" type="submit">作成</Button>
        </form>
      </Modal>
    </>
  );
}

function ServicesPage({
  tenant,
  services,
  canManage,
  refresh,
}: {
  tenant: string;
  services: Service[];
  canManage: boolean;
  refresh: () => Promise<void>;
}) {
  const [formOpen, setFormOpen] = useState(false);
  const [editing, setEditing] = useState<Service | null>(null);
  const [selected, setSelected] = useState<Service | null>(null);
  const [name, setName] = useState("");
  const [title, setTitle] = useState("");
  const [description, setDescription] = useState("");

  function openForm(service?: Service) {
    setEditing(service ?? null);
    setName(service?.name ?? "");
    setTitle(service?.title ?? "");
    setDescription(service?.description ?? "");
    setFormOpen(true);
  }

  async function save(event: FormEvent) {
    event.preventDefault();
    if (editing) {
      await api.updateService(tenant, editing.id, { title, description: description || null });
    } else {
      await api.createService(tenant, { name, title, description: description || null, hub: "hub1" });
    }
    setFormOpen(false);
    await refresh();
  }

  return (
    <>
      <PageHeader
        title="サービス"
        description="SPN Provider と Consumer をサービスごとに登録します。"
        action={canManage && tenant ? <Button onClick={() => openForm()}><Plus className="h-4 w-4" /> 新規作成</Button> : undefined}
      />
      <div className="space-y-3">
        {services.map((service) => (
          <Card key={service.id} className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <h2 className="font-semibold text-white">{service.title}</h2>
              <p className="mt-1 text-sm text-slate-500">{service.name} · hub: {service.hub}</p>
              {service.description && <p className="mt-2 text-sm text-slate-400">{service.description}</p>}
            </div>
            <div className="flex gap-2">
              <Button variant="secondary" onClick={() => setSelected(service)}>接続管理</Button>
              {canManage && <Button variant="ghost" onClick={() => openForm(service)}>編集</Button>}
              {canManage && <Button variant="danger" onClick={async () => {
                if (window.confirm(`${service.title} を削除しますか？`)) {
                  await api.deleteService(tenant, service.id);
                  await refresh();
                }
              }}><Trash2 className="h-4 w-4" /></Button>}
            </div>
          </Card>
        ))}
      </div>
      {!services.length && <Empty tenant={tenant} />}
      <Modal open={formOpen} onOpenChange={setFormOpen} title={editing ? "サービスの編集" : "サービスの新規作成"}>
        <form className="space-y-4" onSubmit={(event) => void save(event)}>
          {!editing && <Field label="サービス名"><Input value={name} onChange={(event) => setName(event.target.value)} required /></Field>}
          <Field label="表示名"><Input value={title} onChange={(event) => setTitle(event.target.value)} required /></Field>
          <Field label="説明"><Input value={description} onChange={(event) => setDescription(event.target.value)} /></Field>
          <Button className="w-full" type="submit">保存</Button>
        </form>
      </Modal>
      {selected && <ServiceConnections tenant={tenant} service={selected} canManage={canManage} onClose={() => setSelected(null)} />}
    </>
  );
}

function ServiceConnections({
  tenant,
  service,
  canManage,
  onClose,
}: {
  tenant: string;
  service: Service;
  canManage: boolean;
  onClose: () => void;
}) {
  const [providers, setProviders] = useState<Endpoint[]>([]);
  const [consumers, setConsumers] = useState<Endpoint[]>([]);
  const [kind, setKind] = useState<"providers" | "consumers">("providers");
  const [registerOpen, setRegisterOpen] = useState(false);
  const [showRevoked, setShowRevoked] = useState(false);
  const [token, setToken] = useState<CertificateToken | null>(null);
  const [name, setName] = useState("");
  const [commonName, setCommonName] = useState("");

  async function load() {
    const [providerList, consumerList] = await Promise.all([
      api.endpoints(tenant, service.id, "providers"),
      api.endpoints(tenant, service.id, "consumers"),
    ]);
    setProviders(providerList);
    setConsumers(consumerList);
  }

  useEffect(() => { void load(); }, []);

  async function register(event: FormEvent) {
    event.preventDefault();
    const issued = await api.createEndpoint(tenant, service.id, kind, { name, common_name: commonName });
    setToken(issued);
    setRegisterOpen(false);
    await load();
  }

  function collection(type: "providers" | "consumers") {
    return (type === "providers" ? providers : consumers).filter((item) => showRevoked || item.status === "active");
  }

  async function revoke(type: "providers" | "consumers", endpoint: Endpoint) {
    if (!window.confirm(`${endpoint.name} の証明書登録を抹消しますか？`)) return;
    await api.revokeEndpoint(tenant, service.id, type, endpoint.id);
    await load();
  }

  return (
    <>
      <Modal open onOpenChange={(open) => !open && onClose()} title={`${service.title} の接続管理`}>
        <div className="mb-4 flex items-center justify-between">
          <label className="flex items-center gap-2 text-sm text-slate-400">
            <input type="checkbox" checked={showRevoked} onChange={(event) => setShowRevoked(event.target.checked)} />
            無効なものも表示
          </label>
        </div>
        <div className="space-y-5">
          {(["providers", "consumers"] as const).map((type) => (
            <div key={type}>
              <div className="mb-2 flex items-center justify-between">
                <h3 className="font-medium text-white">{type === "providers" ? "Provider" : "Consumer"}</h3>
                {canManage && <Button
                  variant="secondary"
                  onClick={() => {
                    setKind(type);
                    setRegisterOpen(true);
                  }}
                ><Plus className="h-4 w-4" /> 登録</Button>}
              </div>
              <div className="space-y-2">
                {collection(type).map((endpoint) => (
                  <div key={endpoint.id} className="flex items-center justify-between rounded-lg bg-slate-950/60 p-3">
                    <div>
                      <p className="text-sm text-slate-200">{endpoint.name}</p>
                      <p className="mt-1 break-all font-mono text-xs text-slate-500">{endpoint.common_name}</p>
                    </div>
                    <div className="flex items-center gap-2">
                      <span className={`rounded px-2 py-1 text-xs ${endpoint.status === "active" ? "bg-emerald-500/15 text-emerald-300" : "bg-slate-700 text-slate-400"}`}>{endpoint.status}</span>
                      {canManage && endpoint.status === "active" && <Button variant="danger" onClick={() => void revoke(type, endpoint)}>抹消</Button>}
                    </div>
                  </div>
                ))}
                {!collection(type).length && <p className="rounded-lg border border-dashed border-line p-4 text-center text-xs text-slate-500">登録なし</p>}
              </div>
            </div>
          ))}
        </div>
      </Modal>
      <Modal open={registerOpen} onOpenChange={setRegisterOpen} title={kind === "providers" ? "Provider の登録" : "Consumer の登録"}>
        <form className="space-y-4" onSubmit={(event) => void register(event)}>
          <Field label="名前"><Input value={name} onChange={(event) => setName(event.target.value)} required /></Field>
          <Field label="Common Name"><Input value={commonName} onChange={(event) => setCommonName(event.target.value)} required /></Field>
          <Button className="w-full" type="submit">登録してトークンを発行</Button>
        </form>
      </Modal>
      <CertificateModal token={token} onClose={() => setToken(null)} />
    </>
  );
}

function CertificateModal({ token, onClose }: { token: CertificateToken | null; onClose: () => void }) {
  return (
    <Modal open={token !== null} onOpenChange={(open) => !open && onClose()} title="クライアント証明書発行情報">
      {token && <div className="space-y-4 text-sm">
        <CopyValue label={`JWT (${token.expires_in_seconds} 秒有効)`} value={token.token} />
        <CopyValue label="step-ca URL" value={token.ca_url} />
        <CopyValue label="Root CA fingerprint" value={token.root_ca_fingerprint} />
        <p className="rounded-lg bg-amber-500/10 p-3 text-xs text-amber-200">この JWT は一度きりの登録情報です。閉じる前に控えてください。</p>
      </div>}
    </Modal>
  );
}

function CopyValue({ label, value }: { label: string; value: string }) {
  return (
    <div>
      <p className="mb-2 text-xs text-slate-400">{label}</p>
      <div className="flex items-start gap-2">
        <pre className="min-w-0 flex-1 overflow-auto rounded-lg bg-slate-950 p-3 font-mono text-xs text-slate-300">{value}</pre>
        <Button variant="secondary" onClick={() => void navigator.clipboard.writeText(value)} aria-label={`${label}をコピー`}><Copy className="h-4 w-4" /></Button>
      </div>
    </div>
  );
}

function BffsPage({
  tenant,
  services,
  bffs,
  canManage,
  refresh,
}: {
  tenant: string;
  services: Service[];
  bffs: Bff[];
  canManage: boolean;
  refresh: () => Promise<void>;
}) {
  const [open, setOpen] = useState(false);
  const [editing, setEditing] = useState<Bff | null>(null);
  const [name, setName] = useState("");
  const [serviceId, setServiceId] = useState("");
  const [commonName, setCommonName] = useState("");
  const [useKeycloak, setUseKeycloak] = useState(true);

  function openForm(bff?: Bff) {
    setEditing(bff ?? null);
    setName(bff?.name ?? "");
    setServiceId("");
    setCommonName("");
    setUseKeycloak(true);
    setOpen(true);
  }

  async function submit(event: FormEvent) {
    event.preventDefault();
    const body = {
      name,
      service_id: Number(serviceId),
      common_name: commonName,
      use_keycloak: useKeycloak,
    };
    if (editing) await api.updateBff(tenant, editing.id, body);
    else await api.createBff(tenant, body);
    setOpen(false);
    await refresh();
  }

  return (
    <>
      <PageHeader title="BFF" description="HTTP サービスを SPN Gateway で公開します。" action={canManage && tenant ? <Button onClick={() => openForm()}><Plus className="h-4 w-4" /> 新規作成</Button> : undefined} />
      <div className="grid gap-4 md:grid-cols-2">
        {bffs.map((bff) => (
          <Card key={bff.id}>
            <div className="flex items-start justify-between">
              <div>
                <h2 className="font-semibold text-white">{bff.name}</h2>
                <a href={`https://${bff.hostname}`} className="mt-1 block text-sm text-accent hover:underline">{bff.hostname}</a>
                <p className="mt-2 break-all font-mono text-xs text-slate-500">{bff.upstream}</p>
              </div>
              <Route className="h-5 w-5 text-accent" />
            </div>
            {canManage && <div className="mt-5 flex justify-end gap-2">
              <Button variant="ghost" onClick={() => openForm(bff)}>変更</Button>
              <Button variant="danger" onClick={async () => {
                if (window.confirm(`${bff.name} を削除しますか？`)) {
                  await api.deleteBff(tenant, bff.id);
                  await refresh();
                }
              }}><Trash2 className="h-4 w-4" /> 削除</Button>
            </div>}
          </Card>
        ))}
      </div>
      {!bffs.length && <Empty tenant={tenant} />}
      <Modal open={open} onOpenChange={setOpen} title={editing ? "BFF の変更" : "BFF の新規作成"}>
        <form className="space-y-4" onSubmit={(event) => void submit(event)}>
          <Field label="BFF 名"><Input value={name} onChange={(event) => setName(event.target.value)} required disabled={Boolean(editing)} /></Field>
          <Field label="サービス"><Select value={serviceId} onChange={(event) => setServiceId(event.target.value)} required><option value="">選択してください</option>{services.map((service) => <option key={service.id} value={service.id}>{service.title}</option>)}</Select></Field>
          <Field label="Consumer Common Name"><Input value={commonName} onChange={(event) => setCommonName(event.target.value)} required /></Field>
          <label className="flex items-center gap-2 text-sm text-slate-300"><input type="checkbox" checked={useKeycloak} onChange={(event) => setUseKeycloak(event.target.checked)} /> Keycloak 認証を有効にする</label>
          <Button className="w-full" type="submit">保存</Button>
        </form>
      </Modal>
    </>
  );
}

function UsersPage({
  tenant,
  users,
  isOwner,
  canManage,
  refresh,
  noTenant,
}: {
  tenant: string;
  users: KeycloakUser[];
  isOwner: boolean;
  canManage: boolean;
  refresh: () => Promise<void>;
  noTenant: boolean;
}) {
  const [open, setOpen] = useState(false);
  const [email, setEmail] = useState("");
  const [firstName, setFirstName] = useState("");
  const [lastName, setLastName] = useState("");
  const [role, setRole] = useState("TenantUser");

  async function invite(event: FormEvent) {
    event.preventDefault();
    await api.inviteUser(tenant, {
      email,
      first_name: firstName,
      last_name: lastName,
      role,
      redirect_uri: `${window.location.origin}/`,
    });
    setOpen(false);
    setEmail("");
    setFirstName("");
    setLastName("");
    await refresh();
  }

  return (
    <>
      <PageHeader title="ユーザ" description="Keycloak の招待、無効化、有効化、削除を行います。" action={isOwner && tenant ? <Button onClick={() => setOpen(true)}><Plus className="h-4 w-4" /> 招待</Button> : undefined} />
      <div className="space-y-3">
        {users.map((user) => (
          <Card key={user.id} className="flex flex-wrap items-center justify-between gap-4">
            <div>
              <p className="font-medium text-white">{user.email ?? user.username}</p>
              <p className="mt-1 text-xs text-slate-500">{user.id}</p>
            </div>
            <div className="flex items-center gap-2">
              <span className={`rounded px-2 py-1 text-xs ${user.enabled ? "bg-emerald-500/15 text-emerald-300" : "bg-slate-700 text-slate-400"}`}>{user.enabled ? "有効" : "無効"}</span>
              {canManage && <Button variant="secondary" onClick={async () => {
                await api.setUserEnabled(tenant, user.id, !user.enabled);
                await refresh();
              }}>{user.enabled ? "無効化" : "有効化"}</Button>}
              {canManage && <Button variant="danger" onClick={async () => {
                if (window.confirm(`${user.email ?? user.username} を削除しますか？`)) {
                  await api.deleteUser(tenant, user.id);
                  await refresh();
                }
              }}><Trash2 className="h-4 w-4" /></Button>}
            </div>
          </Card>
        ))}
      </div>
      {!users.length && <Empty tenant={tenant} />}
      {noTenant && <div className="mt-4 flex justify-end"><Button variant="danger" onClick={async () => {
        if (window.confirm("自分の Keycloak プロフィールを削除しますか？")) {
          await api.deleteProfile();
          await logout();
        }
      }}>孤児プロフィールを削除</Button></div>}
      <Modal open={open} onOpenChange={setOpen} title="ユーザの招待">
        <form className="space-y-4" onSubmit={(event) => void invite(event)}>
          <Field label="メールアドレス"><Input type="email" value={email} onChange={(event) => setEmail(event.target.value)} required /></Field>
          <Field label="姓"><Input value={lastName} onChange={(event) => setLastName(event.target.value)} required /></Field>
          <Field label="名"><Input value={firstName} onChange={(event) => setFirstName(event.target.value)} required /></Field>
          <Field label="役割"><Select value={role} onChange={(event) => setRole(event.target.value)}><option>TenantUser</option><option>TenantManager</option><option>TenantOwner</option></Select></Field>
          <Button className="w-full" type="submit">招待メールを送信</Button>
        </form>
      </Modal>
    </>
  );
}
