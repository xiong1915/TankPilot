export type LicenseType =
  | 'day'
  | 'week'
  | 'month'
  | 'quarter'
  | 'year'
  | 'permanent'
  | 'custom';

export type LicenseStatus = 'unused' | 'active' | 'revoked' | 'expired' | 'disabled';

export type ActivationAction =
  | 'activate'
  | 'idempotent_recover'
  | 'reinstall_recover'
  | 'rebind'
  | 'revoke'
  | 'disable'
  | 'enable'
  | 'extend';

export type ReleaseChannel = 'stable' | 'beta';

export type TermsStatus = 'draft' | 'published' | 'archived';

export interface AdminUser {
  id: string;
  username: string;
  role: string;
  totp_enabled: boolean;
}

export interface AuthSessionResponse {
  admin: AdminUser;
  csrf_token: string;
  totp_enabled: boolean;
  require_totp?: boolean;
}

export interface TotpSetupResponse {
  secret_b32: string;
  otpauth_uri: string;
  issuer: string;
  account: string;
}

export interface Batch {
  id: string;
  name: string;
  note: string;
  license_type: LicenseType;
  duration_days: number | null;
  quantity: number;
  created_by: string;
  created_at: string;
}

export interface MaskedLicense {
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

export interface GenerateLicensesResponse {
  batch: Batch;
  codes: string[];
  licenses: MaskedLicense[];
}

export interface DeviceRecord {
  id: string;
  device_fingerprint_hash: string;
  device_public_key_b64: string;
  device_label: string;
  status: 'active' | 'revoked';
  first_seen_at: string;
  last_seen_at: string;
}

export interface ActivationRecord {
  id: string;
  license_id: string;
  device_id: string;
  action: ActivationAction;
  ip_hash: string;
  app_version: string;
  created_at: string;
}

export interface AuditLogRecord {
  id: string;
  actor_type: 'admin' | 'system' | 'client';
  actor_id: string;
  action: string;
  target_type: string;
  target_id: string;
  detail_json: string;
  ip_hash: string;
  created_at: string;
}

export interface ApiMetricRecord {
  id?: number;
  bucket_hour: string;
  route: string;
  status_code: number;
  count: number;
}

export interface ApiMetricsResponse {
  items: ApiMetricRecord[];
  summary: {
    total_requests: number;
    by_status: Record<string, number>;
    by_route: Record<string, number>;
  };
}

export interface AppRelease {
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
  is_published: number | boolean;
  published_at: string | null;
  created_at: string;
}

export interface TermsVersion {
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

export interface OverviewResponse {
  licenses_by_status: Record<LicenseStatus, number>;
  total_licenses: number;
  total_batches: number;
  active_devices: number;
  revoked_devices: number;
  recent_24h_requests: number;
  recent_24h_errors: number;
  published_terms_version: string | null;
  latest_releases: {
    stable: AppRelease | null;
    beta: AppRelease | null;
  };
}

export interface PaginatedResponse<T> {
  items: T[];
  total: number;
  page: number;
  page_size: number;
}

export interface ApiErrorPayload {
  code?: string;
  message?: string;
  details?: unknown;
}
