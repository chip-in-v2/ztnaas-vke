import type { Bff, CertificateToken, Endpoint, KeycloakUser, Profile, Service, Tenant } from "../types";
import { trackPending } from "./pending";

export class ApiError extends Error {
  constructor(
    message: string,
    public readonly status: number,
  ) {
    super(message);
  }
}

export function accessToken(): string | null {
  const expiresAt = Number(sessionStorage.getItem("ztnaas-expires-at") ?? "0");
  if (Date.now() >= expiresAt) return null;
  return sessionStorage.getItem("ztnaas-access-token");
}

async function request<T>(path: string, init: RequestInit = {}): Promise<T> {
  return trackPending((async () => {
    const token = accessToken();
    const response = await fetch(path, {
      ...init,
      headers: {
        ...(init.body ? { "Content-Type": "application/json" } : {}),
        ...(token ? { Authorization: `Bearer ${token}` } : {}),
        ...init.headers,
      },
    });
    if (response.status === 204) return undefined as T;
    const body = await response.json().catch(() => ({}));
    if (!response.ok) {
      throw new ApiError(String(body.detail ?? "API request failed"), response.status);
    }
    return body as T;
  })());
}

const json = (body: unknown): BodyInit => JSON.stringify(body);

export const api = {
  me: () => request<Profile>("/api/v1/me"),
  tenants: () => request<Tenant[]>("/api/v1/tenants"),
  createTenant: (body: { name: string; title: string }) =>
    request<Tenant>("/api/v1/tenants", { method: "POST", body: json(body) }),
  deleteTenant: (tenant: string) =>
    request<void>(`/api/v1/tenants/${tenant}`, { method: "DELETE" }),
  services: (tenant: string) =>
    request<Service[]>(`/api/v1/tenants/${tenant}/services`),
  createService: (tenant: string, body: object) =>
    request<Service>(`/api/v1/tenants/${tenant}/services`, { method: "POST", body: json(body) }),
  updateService: (tenant: string, id: number, body: object) =>
    request<Service>(`/api/v1/tenants/${tenant}/services/${id}`, { method: "PUT", body: json(body) }),
  deleteService: (tenant: string, id: number) =>
    request<void>(`/api/v1/tenants/${tenant}/services/${id}`, { method: "DELETE" }),
  endpoints: (tenant: string, service: number, kind: "providers" | "consumers") =>
    request<Endpoint[]>(`/api/v1/tenants/${tenant}/services/${service}/${kind}`),
  createEndpoint: (tenant: string, service: number, kind: "providers" | "consumers", body: object) =>
    request<CertificateToken>(
      `/api/v1/tenants/${tenant}/services/${service}/${kind}`,
      { method: "POST", body: json(body) },
    ),
  revokeEndpoint: (tenant: string, service: number, kind: "providers" | "consumers", id: number) =>
    request<void>(`/api/v1/tenants/${tenant}/services/${service}/${kind}/${id}`, { method: "DELETE" }),
  bffs: (tenant: string) => request<Bff[]>(`/api/v1/tenants/${tenant}/bffs`),
  createBff: (tenant: string, body: object) =>
    request<Bff>(`/api/v1/tenants/${tenant}/bffs`, { method: "POST", body: json(body) }),
  updateBff: (tenant: string, id: number, body: object) =>
    request<Bff>(`/api/v1/tenants/${tenant}/bffs/${id}`, { method: "PUT", body: json(body) }),
  deleteBff: (tenant: string, id: number) =>
    request<void>(`/api/v1/tenants/${tenant}/bffs/${id}`, { method: "DELETE" }),
  users: (tenant: string) => request<KeycloakUser[]>(`/api/v1/tenants/${tenant}/users`),
  inviteUser: (tenant: string, body: object) =>
    request<{ status: string }>(`/api/v1/tenants/${tenant}/users/invite`, {
      method: "POST",
      body: json(body),
    }),
  setUserEnabled: (tenant: string, id: string, enabled: boolean) =>
    request<{ enabled: boolean }>(`/api/v1/tenants/${tenant}/users/${id}`, {
      method: "PATCH",
      body: json({ enabled }),
    }),
  deleteUser: (tenant: string, id: string) =>
    request<void>(`/api/v1/tenants/${tenant}/users/${id}`, { method: "DELETE" }),
  deleteProfile: () => request<void>("/api/v1/profile", { method: "DELETE" }),
};
