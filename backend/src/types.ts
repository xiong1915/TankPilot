export type LicenseType =
  | "day"
  | "week"
  | "month"
  | "quarter"
  | "year"
  | "permanent"
  | "custom";

export type LicenseStatus =
  | "unused"
  | "active"
  | "revoked"
  | "expired"
  | "disabled";

export type DeviceStatus = "active" | "revoked";

export type ActivationAction =
  | "activate"
  | "idempotent_recover"
  | "reinstall_recover"
  | "rebind"
  | "revoke"
  | "disable"
  | "enable"
  | "extend";

export type ReleaseChannel = "stable" | "beta";
export type TermsStatus = "draft" | "published" | "archived";

export interface Env {
  DB: D1Database;
  ENVIRONMENT?: string;
  LICENSE_SIGNING_PRIVATE_KEY_PKCS8_B64: string;
  TERMS_SIGNING_PRIVATE_KEY_PKCS8_B64: string;
  ACTIVATION_CODE_HMAC_KEY: string;
  ADMIN_DATA_KEY: string;
  REQUIRE_ADMIN_TOTP?: string;
  ADMIN_CORS_ORIGIN?: string;
  CF_ACCESS_TEAM_DOMAIN?: string;
  CF_ACCESS_POLICY_AUD?: string;
}

export interface AdminUserRow {
  id: string;
  username: string;
  password_hash: string;
  totp_secret_enc: string | null;
  totp_enabled: number;
  role: string;
  is_active: number;
  created_at: string;
  last_login_at: string | null;
}

export interface AdminSessionRow {
  id: string;
  admin_id: string;
  token_hash: string;
  csrf_token: string;
  totp_verified: number;
  ip_hash: string;
  user_agent: string;
  expires_at: string;
  created_at: string;
  revoked_at: string | null;
}

export interface BatchRow {
  id: string;
  name: string;
  note: string;
  license_type: LicenseType;
  duration_days: number | null;
  quantity: number;
  created_by: string;
  created_at: string;
}

export interface LicenseRow {
  id: string;
  batch_id: string | null;
  code_hmac: string;
  code_prefix: string;
  license_type: LicenseType;
  duration_days: number | null;
  status: LicenseStatus;
  bound_device_id: string | null;
  activated_at: string | null;
  expires_at: string | null;
  license_version: number;
  rebind_count: number;
  created_at: string;
  updated_at: string;
}

export interface MaskedLicenseDTO {
  id: string;
  batch_id: string | null;
  code_prefix: string;
  code_masked: string;
  license_type: LicenseType;
  duration_days: number | null;
  status: LicenseStatus;
  bound_device_id: string | null;
  activated_at: string | null;
  expires_at: string | null;
  license_version: number;
  rebind_count: number;
  created_at: string;
  updated_at: string;
}

export interface DeviceRow {
  id: string;
  device_fingerprint_hash: string;
  device_public_key_b64: string;
  device_label: string;
  status: DeviceStatus;
  first_seen_at: string;
  last_seen_at: string;
}

export interface ActivationRow {
  id: string;
  license_id: string;
  device_id: string;
  action: ActivationAction;
  ip_hash: string;
  app_version: string;
  created_at: string;
}

export interface AuditLogRow {
  id: string;
  actor_type: "admin" | "system" | "client";
  actor_id: string;
  action: string;
  target_type: string;
  target_id: string;
  detail_json: string;
  ip_hash: string;
  created_at: string;
}

export interface ApiMetricRow {
  id: number;
  bucket_hour: string;
  route: string;
  status_code: number;
  count: number;
}

export interface AppReleaseRow {
  id: string;
  version: string;
  version_code: number;
  channel: ReleaseChannel;
  download_url: string;
  sha256: string;
  size_bytes: number;
  min_supported_version_code: number;
  changelog_md: string;
  manifest_payload_json: string;
  manifest_signature_b64: string;
  is_published: number;
  published_at: string | null;
  created_at: string;
}

export interface TermsVersionRow {
  id: string;
  version: string;
  version_code: number;
  title: string;
  content_text: string;
  content_sha256: string;
  effective_at: string;
  status: TermsStatus;
  signature_b64: string;
  published_at: string | null;
  created_at: string;
}

export interface LicenseCredentialPayload {
  schema_version: 1;
  env: string;
  license_id: string;
  device_id: string;
  device_public_key_sha256: string;
  license_type: LicenseType;
  issued_at: string;
  server_time: string;
  expires_at: string | null;
  offline_grace_until: string;
  license_version: number;
  status: LicenseStatus;
}

export interface SignedLicenseCredential {
  payload: LicenseCredentialPayload;
  signature_b64: string;
}

export interface TermsManifestPayload {
  schema_version: 1;
  version: string;
  version_code: number;
  title: string;
  content_text: string;
  content_sha256: string;
  effective_at: string;
  published_at: string;
}

export interface SignedTermsManifest {
  payload: TermsManifestPayload;
  signature_b64: string;
}

export interface PopVerifiedContext {
  deviceId: string;
  devicePublicKeyB64: string;
  devicePublicKeySha256: string;
  rawBody: string;
  timestamp: number;
  nonce: string;
}

export interface AdminContextData {
  admin: {
    id: string;
    username: string;
    role: string;
    totp_enabled: boolean;
  };
  session: {
    id: string;
    csrf_token: string;
    totp_verified: boolean;
  };
}

export interface AppVariables {
  pop?: PopVerifiedContext;
  adminAuth?: AdminContextData;
  suppressResponseLog?: boolean;
  ipHash?: string;
}
