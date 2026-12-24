-- TankPilot D1 Initial Schema (SPEC.md §4.2)
PRAGMA foreign_keys = ON;

CREATE TABLE IF NOT EXISTS admin_users (
  id TEXT PRIMARY KEY,
  username TEXT NOT NULL UNIQUE,
  password_hash TEXT NOT NULL,
  totp_secret_enc TEXT,
  totp_enabled INTEGER NOT NULL DEFAULT 0,
  role TEXT NOT NULL DEFAULT 'superadmin',
  is_active INTEGER NOT NULL DEFAULT 1,
  created_at TEXT NOT NULL,
  last_login_at TEXT
);

CREATE TABLE IF NOT EXISTS admin_sessions (
  id TEXT PRIMARY KEY,
  admin_id TEXT NOT NULL REFERENCES admin_users(id) ON DELETE CASCADE,
  token_hash TEXT NOT NULL UNIQUE,
  csrf_token TEXT NOT NULL,
  totp_verified INTEGER NOT NULL DEFAULT 0,
  ip_hash TEXT NOT NULL,
  user_agent TEXT NOT NULL,
  expires_at TEXT NOT NULL,
  created_at TEXT NOT NULL,
  revoked_at TEXT
);

CREATE INDEX IF NOT EXISTS idx_admin_sessions_admin_id ON admin_sessions(admin_id);
CREATE INDEX IF NOT EXISTS idx_admin_sessions_expires_at ON admin_sessions(expires_at);

CREATE TABLE IF NOT EXISTS batches (
  id TEXT PRIMARY KEY,
  name TEXT NOT NULL,
  note TEXT NOT NULL DEFAULT '',
  license_type TEXT NOT NULL CHECK(license_type IN ('day','week','month','quarter','year','permanent','custom')),
  duration_days INTEGER,
  quantity INTEGER NOT NULL,
  created_by TEXT NOT NULL REFERENCES admin_users(id),
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_batches_created_at ON batches(created_at DESC);

CREATE TABLE IF NOT EXISTS devices (
  id TEXT PRIMARY KEY,
  device_fingerprint_hash TEXT NOT NULL,
  device_public_key_b64 TEXT NOT NULL UNIQUE,
  device_label TEXT NOT NULL DEFAULT '',
  status TEXT NOT NULL CHECK(status IN ('active','revoked')),
  first_seen_at TEXT NOT NULL,
  last_seen_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_devices_fingerprint_hash ON devices(device_fingerprint_hash);
CREATE INDEX IF NOT EXISTS idx_devices_status ON devices(status);

CREATE TABLE IF NOT EXISTS licenses (
  id TEXT PRIMARY KEY,
  batch_id TEXT REFERENCES batches(id),
  code_hmac TEXT NOT NULL UNIQUE,
  code_prefix TEXT NOT NULL,
  license_type TEXT NOT NULL CHECK(license_type IN ('day','week','month','quarter','year','permanent','custom')),
  duration_days INTEGER,
  status TEXT NOT NULL CHECK(status IN ('unused','active','revoked','expired','disabled')),
  bound_device_id TEXT REFERENCES devices(id),
  activated_at TEXT,
  expires_at TEXT,
  license_version INTEGER NOT NULL DEFAULT 1,
  rebind_count INTEGER NOT NULL DEFAULT 0,
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_licenses_batch_id ON licenses(batch_id);
CREATE INDEX IF NOT EXISTS idx_licenses_status ON licenses(status);
CREATE INDEX IF NOT EXISTS idx_licenses_bound_device_id ON licenses(bound_device_id);
CREATE INDEX IF NOT EXISTS idx_licenses_created_at ON licenses(created_at DESC);

CREATE TABLE IF NOT EXISTS device_nonces (
  nonce TEXT PRIMARY KEY,
  device_id TEXT NOT NULL,
  expires_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_device_nonces_expires_at ON device_nonces(expires_at);

CREATE TABLE IF NOT EXISTS activations (
  id TEXT PRIMARY KEY,
  license_id TEXT NOT NULL REFERENCES licenses(id),
  device_id TEXT NOT NULL REFERENCES devices(id),
  action TEXT NOT NULL CHECK(action IN ('activate','idempotent_recover','reinstall_recover','rebind','revoke','disable','enable','extend')),
  ip_hash TEXT NOT NULL,
  app_version TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_activations_license_action_created ON activations(license_id, action, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_activations_device_id ON activations(device_id);
CREATE INDEX IF NOT EXISTS idx_activations_created_at ON activations(created_at DESC);

CREATE TABLE IF NOT EXISTS audit_logs (
  id TEXT PRIMARY KEY,
  actor_type TEXT NOT NULL CHECK(actor_type IN ('admin','system','client')),
  actor_id TEXT NOT NULL,
  action TEXT NOT NULL,
  target_type TEXT NOT NULL,
  target_id TEXT NOT NULL,
  detail_json TEXT NOT NULL,
  ip_hash TEXT NOT NULL,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_audit_logs_created_at ON audit_logs(created_at DESC);
CREATE INDEX IF NOT EXISTS idx_audit_logs_action ON audit_logs(action);

CREATE TABLE IF NOT EXISTS api_metrics (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  bucket_hour TEXT NOT NULL,
  route TEXT NOT NULL,
  status_code INTEGER NOT NULL,
  count INTEGER NOT NULL DEFAULT 0,
  UNIQUE(bucket_hour, route, status_code)
);

CREATE INDEX IF NOT EXISTS idx_api_metrics_bucket_hour ON api_metrics(bucket_hour DESC);

CREATE TABLE IF NOT EXISTS app_releases (
  id TEXT PRIMARY KEY,
  version TEXT NOT NULL,
  version_code INTEGER NOT NULL,
  channel TEXT NOT NULL CHECK(channel IN ('stable','beta')),
  download_url TEXT NOT NULL,
  sha256 TEXT NOT NULL,
  size_bytes INTEGER NOT NULL,
  min_supported_version_code INTEGER NOT NULL DEFAULT 1,
  changelog_md TEXT NOT NULL,
  manifest_payload_json TEXT NOT NULL,
  manifest_signature_b64 TEXT NOT NULL,
  is_published INTEGER NOT NULL DEFAULT 0,
  published_at TEXT,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_app_releases_channel_pub_ver ON app_releases(channel, is_published, version_code DESC);
CREATE UNIQUE INDEX IF NOT EXISTS idx_app_releases_channel_version ON app_releases(channel, version);

CREATE TABLE IF NOT EXISTS terms_versions (
  id TEXT PRIMARY KEY,
  version TEXT NOT NULL UNIQUE,
  version_code INTEGER NOT NULL UNIQUE,
  title TEXT NOT NULL,
  content_text TEXT NOT NULL,
  content_sha256 TEXT NOT NULL,
  effective_at TEXT NOT NULL,
  status TEXT NOT NULL CHECK(status IN ('draft','published','archived')),
  signature_b64 TEXT NOT NULL,
  published_at TEXT,
  created_at TEXT NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_terms_versions_status_code ON terms_versions(status, version_code DESC);

CREATE TABLE IF NOT EXISTS rate_limit_buckets (
  bucket_key TEXT PRIMARY KEY,
  count INTEGER NOT NULL,
  reset_at INTEGER NOT NULL
);

CREATE INDEX IF NOT EXISTS idx_rate_limit_buckets_reset_at ON rate_limit_buckets(reset_at);
