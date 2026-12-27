export type Profile = {
  subject: string;
  name: string;
  email: string | null;
  gravatar_url: string | null;
  roles: string[];
  realm: string;
};

export type Tenant = {
  name: string;
  title: string;
  owner_subject: string;
  keycloak_realm: string;
  created_at: string;
};

export type Service = {
  id: number;
  name: string;
  title: string;
  description: string | null;
  hub: string;
};

export type Endpoint = {
  id: number;
  name: string;
  common_name: string;
  status: "active" | "revoked";
  created_at: string;
};

export type CertificateToken = {
  token: string;
  expires_in_seconds: number;
  ca_url: string;
  root_ca_fingerprint: string;
};

export type Bff = {
  id: number;
  name: string;
  hostname: string;
  upstream: string;
  keycloak_client_id: string;
};

export type KeycloakUser = {
  id: string;
  username: string;
  email?: string;
  enabled: boolean;
  realmRoles?: string[];
};

export type AuthConfig = {
  keycloak_url: string;
  client_id: string;
  master_realm: string;
  redirect_uri: string;
};
