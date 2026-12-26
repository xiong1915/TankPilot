import { Hono } from "hono";
import type {
  ActivationRow,
  AdminUserRow,
  ApiMetricRow,
  AppReleaseRow,
  AppVariables,
  AuditLogRow,
  BatchRow,
  DeviceRow,
  Env,
  LicenseRow,
  LicenseStatus,
  LicenseType,
  MaskedLicenseDTO,
  TermsVersionRow,
} from "../types.js";
import {
  buildOtpAuthUri,
  decryptAesGcm,
  encryptAesGcm,
  generateActivationCode,
  generateOpaqueTokenHex,
  generateTotpSecretB32,
  hashIpAddress,
  hmacSha256Hex,
  isValidB64urlNoPad,
  maskActivationCodePrefix,
  sha256Hex,
  signTermsManifest,
  verifyPassword,
  verifyTotpCode,
} from "../crypto.js";
import {
  ADMIN_SESSION_TTL_SECONDS,
  adminAuthMiddleware,
  buildClearSessionCookieHeader,
  buildSessionCookieHeader,
  writeAuditLog,
} from "../middleware/auth.js";
import { consumeRateLimit, getClientIp } from "../middleware/rate_limit.js";

const VALID_LICENSE_TYPES = new Set<LicenseType>([
  "day",
  "week",
  "month",
  "quarter",
  "year",
  "permanent",
  "custom",
]);

const TYPE_DEFAULT_DAYS: Record<Exclude<LicenseType, "permanent" | "custom">, number> = {
  day: 1,
  week: 7,
  month: 30,
  quarter: 90,
  year: 365,
};

function toMaskedLicense(row: LicenseRow): MaskedLicenseDTO {
  return {
    id: row.id,
    batch_id: row.batch_id,
    code_prefix: row.code_prefix,
    code_masked: maskActivationCodePrefix(row.code_prefix),
    license_type: row.license_type,
    duration_days: row.duration_days,
    status: row.status,
    bound_device_id: row.bound_device_id,
    activated_at: row.activated_at,
    expires_at: row.expires_at,
    license_version: row.license_version,
    rebind_count: row.rebind_count,
    created_at: row.created_at,
    updated_at: row.updated_at,
  };
}

function parsePagination(
  pageParam: string | undefined,
  pageSizeParam: string | undefined
): { page: number; pageSize: number; offset: number } {
  const rawPage = Number(pageParam ?? 1);
  const rawSize = Number(pageSizeParam ?? 20);
  const page = Number.isInteger(rawPage) && rawPage >= 1 ? rawPage : 1;
  const pageSize =
    Number.isInteger(rawSize) && rawSize >= 1 ? Math.min(rawSize, 100) : 20;
  return { page, pageSize, offset: (page - 1) * pageSize };
}

function resolveDurationDays(
  licenseType: LicenseType,
  rawDurationDays: unknown
): { ok: true; days: number | null } | { ok: false; message: string } {
  if (licenseType === "permanent") {
    return { ok: true, days: null };
  }
  if (rawDurationDays === undefined || rawDurationDays === null || rawDurationDays === "") {
    if (licenseType === "custom") {
      return { ok: false, message: "custom 类型必须填写正整数 duration_days" };
    }
    return { ok: true, days: TYPE_DEFAULT_DAYS[licenseType] };
  }
  const num = Number(rawDurationDays);
  if (!Number.isInteger(num) || num < 1 || num > 36500) {
    return { ok: false, message: "duration_days 必须为 1 到 36500 的整数" };
  }
  return { ok: true, days: num };
}

function csvEscape(value: string | number | null | undefined): string {
  const raw = value === null || value === undefined ? "" : String(value);
  const safe = /^[=+\-@\t\r]/.test(raw) ? `'${raw}` : raw;
  if (/[",\r\n]/.test(safe)) {
    return `"${safe.replace(/"/g, '""')}"`;
  }
  return safe;
}

export const adminRoutes = new Hono<{ Bindings: Env; Variables: AppVariables }>();

// ----------------------------------------------------------------------------
// Unauthenticated Login Endpoint (Rate Limited: 5 / 5 min per IP + username)
// ----------------------------------------------------------------------------
adminRoutes.post("/auth/login", async (c) => {
  let body: { username?: unknown; password?: unknown; totp_code?: unknown };
  try {
    body = await c.req.json<typeof body>();
  } catch {
    return c.json({ code: "INVALID_JSON", message: "请求体必须是合法 JSON" }, 400);
  }

  const username = typeof body.username === "string" ? body.username.trim() : "";
  const password = typeof body.password === "string" ? body.password : "";
  const totpCode = typeof body.totp_code === "string" ? body.totp_code.trim() : "";

  if (!username || !password) {
    return c.json(
      { code: "INVALID_REQUEST", message: "用户名和密码不能为空" },
      400
    );
  }

  const ipHash = await hashIpAddress(getClientIp(c));
  c.set("ipHash", ipHash);

  const rl = await consumeRateLimit(
    c.env.DB,
    `login:${ipHash}:${username.toLowerCase()}`,
    5,
    300
  );
  c.header("X-RateLimit-Limit", String(rl.limit));
  c.header("X-RateLimit-Remaining", String(Math.max(0, rl.limit - rl.count)));
  c.header("X-RateLimit-Reset", String(rl.resetAt));
  if (!rl.allowed) {
    c.header("Retry-After", String(rl.retryAfterSeconds));
    return c.json(
      {
        code: "RATE_LIMITED",
        message: "登录尝试过于频繁，请 5 分钟后再试",
        retry_after_seconds: rl.retryAfterSeconds,
      },
      429
    );
  }

  const user = await c.env.DB.prepare("SELECT * FROM admin_users WHERE username = ?")
    .bind(username)
    .first<AdminUserRow>();

  if (!user) {
    return c.json({ code: "INVALID_CREDENTIALS", message: "用户名或密码错误" }, 401);
  }

  const passwordValid = await verifyPassword(password, user.password_hash);
  if (!passwordValid) {
    await writeAuditLog(c, {
      actorType: "admin",
      actorId: user.id,
      action: "admin.login_failed",
      targetType: "admin_user",
      targetId: user.id,
      detail: { reason: "invalid_password" },
    });
    return c.json({ code: "INVALID_CREDENTIALS", message: "用户名或密码错误" }, 401);
  }

  if (user.is_active !== 1) {
    return c.json({ code: "ACCOUNT_DISABLED", message: "管理员账号已被禁用" }, 403);
  }

  const totpEnabled = user.totp_enabled === 1;
  if (totpEnabled) {
    if (!totpCode) {
      return c.json(
        { code: "TOTP_REQUIRED", message: "请输入 6 位 TOTP 动态口令" },
        403
      );
    }
    if (!user.totp_secret_enc) {
      return c.json(
        { code: "TOTP_MISCONFIGURED", message: "TOTP 密钥配置异常" },
        500
      );
    }
    let secretB32: string;
    try {
      secretB32 = await decryptAesGcm(c.env.ADMIN_DATA_KEY, user.totp_secret_enc);
    } catch {
      return c.json(
        { code: "TOTP_DECRYPT_FAILED", message: "无法解密管理员 TOTP 密钥" },
        500
      );
    }
    const totpValid = await verifyTotpCode(secretB32, totpCode);
    if (!totpValid) {
      await writeAuditLog(c, {
        actorType: "admin",
        actorId: user.id,
        action: "admin.login_failed",
        targetType: "admin_user",
        targetId: user.id,
        detail: { reason: "invalid_totp" },
      });
      return c.json({ code: "INVALID_TOTP", message: "TOTP 动态口令错误" }, 401);
    }
  }

  const nowDate = new Date();
  const nowIso = nowDate.toISOString();
  const rawToken = generateOpaqueTokenHex(32);
  const tokenHash = await sha256Hex(rawToken);
  const csrfToken = generateOpaqueTokenHex(32);
  const sessionId = crypto.randomUUID();
  const expiresAt = new Date(
    nowDate.getTime() + ADMIN_SESSION_TTL_SECONDS * 1000
  ).toISOString();
  const userAgent = (c.req.header("User-Agent") ?? "").slice(0, 200);

  await c.env.DB.batch([
    c.env.DB.prepare(
      `INSERT INTO admin_sessions (id, admin_id, token_hash, csrf_token, totp_verified, ip_hash, user_agent, expires_at, created_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`
    ).bind(
      sessionId,
      user.id,
      tokenHash,
      csrfToken,
      totpEnabled ? 1 : 0,
      ipHash,
      userAgent,
      expiresAt,
      nowIso
    ),
    c.env.DB.prepare("UPDATE admin_users SET last_login_at = ? WHERE id = ?").bind(
      nowIso,
      user.id
    ),
  ]);

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: user.id,
    action: "admin.login",
    targetType: "admin_session",
    targetId: sessionId,
    detail: { totp_verified: totpEnabled },
  });

  const requireTotp = (c.env.REQUIRE_ADMIN_TOTP ?? "1") === "1";
  c.header("Set-Cookie", buildSessionCookieHeader(rawToken, c.req.url));
  return c.json({
    admin: {
      id: user.id,
      username: user.username,
      role: user.role,
      totp_enabled: totpEnabled,
    },
    csrf_token: csrfToken,
    totp_enabled: totpEnabled,
    require_totp: requireTotp,
  });
});

// ----------------------------------------------------------------------------
// All routes below require authenticated Admin Session + CSRF (+ TOTP policy)
// ----------------------------------------------------------------------------
adminRoutes.use("/*", adminAuthMiddleware);

adminRoutes.post("/auth/logout", async (c) => {
  const auth = c.get("adminAuth")!;
  await c.env.DB.prepare("UPDATE admin_sessions SET revoked_at = ? WHERE id = ?")
    .bind(new Date().toISOString(), auth.session.id)
    .run();

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.logout",
    targetType: "admin_session",
    targetId: auth.session.id,
  });

  c.header("Set-Cookie", buildClearSessionCookieHeader(c.req.url));
  return c.json({ ok: true });
});

adminRoutes.get("/auth/me", (c) => {
  const auth = c.get("adminAuth")!;
  const requireTotp = (c.env.REQUIRE_ADMIN_TOTP ?? "1") === "1";
  return c.json({
    admin: auth.admin,
    csrf_token: auth.session.csrf_token,
    totp_enabled: auth.admin.totp_enabled,
    require_totp: requireTotp,
  });
});

adminRoutes.post("/auth/totp/setup", async (c) => {
  const auth = c.get("adminAuth")!;
  if (auth.admin.totp_enabled) {
    return c.json(
      { code: "TOTP_ALREADY_ENABLED", message: "TOTP 已启用，不可重复初始化" },
      409
    );
  }
  const secretB32 = generateTotpSecretB32();
  const encrypted = await encryptAesGcm(c.env.ADMIN_DATA_KEY, secretB32);

  await c.env.DB.prepare("UPDATE admin_users SET totp_secret_enc = ? WHERE id = ?")
    .bind(encrypted, auth.admin.id)
    .run();

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.totp_setup",
    targetType: "admin_user",
    targetId: auth.admin.id,
  });

  return c.json({
    secret_b32: secretB32,
    otpauth_uri: buildOtpAuthUri(secretB32, auth.admin.username),
    issuer: "TankPilot",
    account: auth.admin.username,
  });
});

adminRoutes.post("/auth/totp/enable", async (c) => {
  const auth = c.get("adminAuth")!;
  let body: { totp_code?: unknown };
  try {
    body = await c.req.json<typeof body>();
  } catch {
    return c.json({ code: "INVALID_JSON", message: "请求体必须是合法 JSON" }, 400);
  }
  const totpCode = typeof body.totp_code === "string" ? body.totp_code.trim() : "";
  if (!totpCode) {
    return c.json({ code: "INVALID_REQUEST", message: "缺少 totp_code" }, 400);
  }

  const user = await c.env.DB.prepare(
    "SELECT totp_secret_enc, totp_enabled FROM admin_users WHERE id = ?"
  )
    .bind(auth.admin.id)
    .first<{ totp_secret_enc: string | null; totp_enabled: number }>();

  if (!user || !user.totp_secret_enc) {
    return c.json(
      { code: "TOTP_NOT_SETUP", message: "请先调用 /auth/totp/setup 生成密钥" },
      400
    );
  }

  const secretB32 = await decryptAesGcm(c.env.ADMIN_DATA_KEY, user.totp_secret_enc);
  const valid = await verifyTotpCode(secretB32, totpCode);
  if (!valid) {
    return c.json({ code: "INVALID_TOTP", message: "TOTP 验证码错误" }, 401);
  }

  await c.env.DB.batch([
    c.env.DB.prepare("UPDATE admin_users SET totp_enabled = 1 WHERE id = ?").bind(
      auth.admin.id
    ),
    c.env.DB.prepare("UPDATE admin_sessions SET totp_verified = 1 WHERE id = ?").bind(
      auth.session.id
    ),
  ]);

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.totp_enable",
    targetType: "admin_user",
    targetId: auth.admin.id,
  });

  return c.json({ ok: true, totp_enabled: true });
});

// ----------------------------------------------------------------------------
// Overview
// ----------------------------------------------------------------------------
adminRoutes.get("/overview", async (c) => {
  const statusCounts = await c.env.DB.prepare(
    "SELECT status, COUNT(*) AS cnt FROM licenses GROUP BY status"
  ).all<{ status: LicenseStatus; cnt: number }>();

  const licenses_by_status: Record<LicenseStatus, number> = {
    unused: 0,
    active: 0,
    revoked: 0,
    expired: 0,
    disabled: 0,
  };
  let total_licenses = 0;
  for (const row of statusCounts.results) {
    licenses_by_status[row.status] = row.cnt;
    total_licenses += row.cnt;
  }

  const batchCountRow = await c.env.DB.prepare(
    "SELECT COUNT(*) AS cnt FROM batches"
  ).first<{ cnt: number }>();

  const deviceCounts = await c.env.DB.prepare(
    "SELECT status, COUNT(*) AS cnt FROM devices GROUP BY status"
  ).all<{ status: string; cnt: number }>();
  let active_devices = 0;
  let revoked_devices = 0;
  for (const row of deviceCounts.results) {
    if (row.status === "active") active_devices = row.cnt;
    if (row.status === "revoked") revoked_devices = row.cnt;
  }

  const cutoff24h = new Date(Date.now() - 24 * 3600 * 1000)
    .toISOString()
    .slice(0, 13) + ":00:00Z";
  const metrics24h = await c.env.DB.prepare(
    `SELECT
       COALESCE(SUM(count), 0) AS total_requests,
       COALESCE(SUM(CASE WHEN status_code >= 400 THEN count ELSE 0 END), 0) AS total_errors
     FROM api_metrics WHERE bucket_hour >= ?`
  )
    .bind(cutoff24h)
    .first<{ total_requests: number; total_errors: number }>();

  const latestTerms = await c.env.DB.prepare(
    "SELECT version FROM terms_versions WHERE status = 'published' ORDER BY version_code DESC LIMIT 1"
  ).first<{ version: string }>();

  const latestStable = await c.env.DB.prepare(
    "SELECT id, version, version_code, channel, published_at FROM app_releases WHERE channel = 'stable' AND is_published = 1 ORDER BY version_code DESC LIMIT 1"
  ).first();
  const latestBeta = await c.env.DB.prepare(
    "SELECT id, version, version_code, channel, published_at FROM app_releases WHERE channel = 'beta' AND is_published = 1 ORDER BY version_code DESC LIMIT 1"
  ).first();

  return c.json({
    licenses_by_status,
    total_licenses,
    total_batches: batchCountRow?.cnt ?? 0,
    active_devices,
    revoked_devices,
    recent_24h_requests: metrics24h?.total_requests ?? 0,
    recent_24h_errors: metrics24h?.total_errors ?? 0,
    published_terms_version: latestTerms?.version ?? null,
    latest_releases: {
      stable: latestStable ?? null,
      beta: latestBeta ?? null,
    },
  });
});

// ----------------------------------------------------------------------------
// Batches & License Generation
// ----------------------------------------------------------------------------
adminRoutes.get("/batches", async (c) => {
  const { page, pageSize, offset } = parsePagination(
    c.req.query("page"),
    c.req.query("page_size")
  );
  const totalRow = await c.env.DB.prepare("SELECT COUNT(*) AS cnt FROM batches").first<{
    cnt: number;
  }>();
  const rows = await c.env.DB.prepare(
    "SELECT * FROM batches ORDER BY created_at DESC LIMIT ? OFFSET ?"
  )
    .bind(pageSize, offset)
    .all<BatchRow>();

  return c.json({
    items: rows.results,
    total: totalRow?.cnt ?? 0,
    page,
    page_size: pageSize,
  });
});

adminRoutes.post("/batches", async (c) => {
  const auth = c.get("adminAuth")!;
  let body: {
    name?: unknown;
    note?: unknown;
    license_type?: unknown;
    duration_days?: unknown;
    quantity?: unknown;
  };
  try {
    body = await c.req.json<typeof body>();
  } catch {
    return c.json({ code: "INVALID_JSON", message: "请求体必须是合法 JSON" }, 400);
  }

  const name = typeof body.name === "string" ? body.name.trim() : "";
  if (!name || name.length > 100) {
    return c.json({ code: "INVALID_REQUEST", message: "批次名称不能为空且不超过 100 字符" }, 400);
  }
  const note = typeof body.note === "string" ? body.note.trim().slice(0, 500) : "";
  const licenseType = body.license_type as LicenseType;
  if (!VALID_LICENSE_TYPES.has(licenseType)) {
    return c.json({ code: "INVALID_LICENSE_TYPE", message: "无效的授权类型" }, 400);
  }
  const durRes = resolveDurationDays(licenseType, body.duration_days);
  if (!durRes.ok) {
    return c.json({ code: "INVALID_DURATION_DAYS", message: durRes.message }, 400);
  }

  const qty = body.quantity === undefined ? 0 : Number(body.quantity);
  if (!Number.isInteger(qty) || qty < 0 || qty > 1000) {
    return c.json({ code: "INVALID_QUANTITY", message: "quantity 必须为 0-1000 整数" }, 400);
  }

  const batch: BatchRow = {
    id: crypto.randomUUID(),
    name,
    note,
    license_type: licenseType,
    duration_days: durRes.days,
    quantity: qty,
    created_by: auth.admin.id,
    created_at: new Date().toISOString(),
  };

  await c.env.DB.prepare(
    `INSERT INTO batches (id, name, note, license_type, duration_days, quantity, created_by, created_at)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?)`
  )
    .bind(
      batch.id,
      batch.name,
      batch.note,
      batch.license_type,
      batch.duration_days,
      batch.quantity,
      batch.created_by,
      batch.created_at
    )
    .run();

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.batch_create",
    targetType: "batch",
    targetId: batch.id,
    detail: { name: batch.name, license_type: batch.license_type, quantity: batch.quantity },
  });

  return c.json({ batch }, 201);
});

adminRoutes.post("/licenses/generate", async (c) => {
  // Prevent any response logging middleware from capturing plaintext activation codes
  c.set("suppressResponseLog", true);

  const auth = c.get("adminAuth")!;
  let body: {
    batch_id?: unknown;
    name?: unknown;
    note?: unknown;
    license_type?: unknown;
    duration_days?: unknown;
    quantity?: unknown;
  };
  try {
    body = await c.req.json<typeof body>();
  } catch {
    return c.json({ code: "INVALID_JSON", message: "请求体必须是合法 JSON" }, 400);
  }

  const nowIso = new Date().toISOString();
  let batch: BatchRow | null = null;
  let qty = Number(body.quantity ?? 0);

  if (typeof body.batch_id === "string" && body.batch_id.trim()) {
    batch = await c.env.DB.prepare("SELECT * FROM batches WHERE id = ?")
      .bind(body.batch_id.trim())
      .first<BatchRow>();
    if (!batch) {
      return c.json({ code: "BATCH_NOT_FOUND", message: "指定批次不存在" }, 404);
    }
    if (body.quantity === undefined) {
      qty = batch.quantity > 0 ? batch.quantity : 1;
    }
  } else {
    const name = typeof body.name === "string" ? body.name.trim() : "";
    if (!name || name.length > 100) {
      return c.json(
        { code: "INVALID_REQUEST", message: "需提供 batch_id 或合法的批次 name" },
        400
      );
    }
    const licenseType = body.license_type as LicenseType;
    if (!VALID_LICENSE_TYPES.has(licenseType)) {
      return c.json({ code: "INVALID_LICENSE_TYPE", message: "无效的授权类型" }, 400);
    }
    const durRes = resolveDurationDays(licenseType, body.duration_days);
    if (!durRes.ok) {
      return c.json({ code: "INVALID_DURATION_DAYS", message: durRes.message }, 400);
    }
    if (!Number.isInteger(qty) || qty < 1 || qty > 500) {
      return c.json({ code: "INVALID_QUANTITY", message: "生成数量必须为 1-500 整数" }, 400);
    }

    batch = {
      id: crypto.randomUUID(),
      name,
      note: typeof body.note === "string" ? body.note.trim().slice(0, 500) : "",
      license_type: licenseType,
      duration_days: durRes.days,
      quantity: qty,
      created_by: auth.admin.id,
      created_at: nowIso,
    };

    await c.env.DB.prepare(
      `INSERT INTO batches (id, name, note, license_type, duration_days, quantity, created_by, created_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?)`
    )
      .bind(
        batch.id,
        batch.name,
        batch.note,
        batch.license_type,
        batch.duration_days,
        batch.quantity,
        batch.created_by,
        batch.created_at
      )
      .run();
  }

  if (!Number.isInteger(qty) || qty < 1 || qty > 500) {
    return c.json({ code: "INVALID_QUANTITY", message: "生成数量必须为 1-500 整数" }, 400);
  }

  const codes: string[] = [];
  const licenseRows: LicenseRow[] = [];
  const stmts: D1PreparedStatement[] = [];

  for (let i = 0; i < qty; i++) {
    const { code, codePrefix } = await generateActivationCode();
    const codeHmac = await hmacSha256Hex(c.env.ACTIVATION_CODE_HMAC_KEY, code);
    const licRow: LicenseRow = {
      id: crypto.randomUUID(),
      batch_id: batch.id,
      code_hmac: codeHmac,
      code_prefix: codePrefix,
      license_type: batch.license_type,
      duration_days: batch.duration_days,
      status: "unused",
      bound_device_id: null,
      activated_at: null,
      expires_at: null,
      license_version: 1,
      rebind_count: 0,
      created_at: nowIso,
      updated_at: nowIso,
    };
    codes.push(code);
    licenseRows.push(licRow);
    stmts.push(
      c.env.DB.prepare(
        `INSERT INTO licenses (id, batch_id, code_hmac, code_prefix, license_type, duration_days, status, bound_device_id, activated_at, expires_at, license_version, rebind_count, created_at, updated_at)
         VALUES (?, ?, ?, ?, ?, ?, 'unused', NULL, NULL, NULL, 1, 0, ?, ?)`
      ).bind(
        licRow.id,
        licRow.batch_id,
        licRow.code_hmac,
        licRow.code_prefix,
        licRow.license_type,
        licRow.duration_days,
        licRow.created_at,
        licRow.updated_at
      )
    );
  }

  // Update batch quantity to actual total generated in this batch
  const countInBatchRow = await c.env.DB.prepare(
    "SELECT COUNT(*) AS cnt FROM licenses WHERE batch_id = ?"
  )
    .bind(batch.id)
    .first<{ cnt: number }>();
  const newTotalQty = (countInBatchRow?.cnt ?? 0) + qty;
  stmts.push(
    c.env.DB.prepare("UPDATE batches SET quantity = ? WHERE id = ?").bind(
      newTotalQty,
      batch.id
    )
  );
  batch = { ...batch, quantity: newTotalQty };

  await c.env.DB.batch(stmts);

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.licenses_generate",
    targetType: "batch",
    targetId: batch.id,
    detail: {
      batch_name: batch.name,
      license_type: batch.license_type,
      generated_count: qty,
    },
  });

  return c.json(
    {
      batch,
      codes,
      licenses: licenseRows.map(toMaskedLicense),
    },
    201
  );
});

// ----------------------------------------------------------------------------
// Licenses Query, Export & Lifecycle Mutations
// ----------------------------------------------------------------------------
adminRoutes.get("/licenses/export", async (c) => {
  const status = c.req.query("status")?.trim();
  const batchId = c.req.query("batch_id")?.trim();

  const where: string[] = [];
  const binds: string[] = [];
  if (status) {
    where.push("status = ?");
    binds.push(status);
  }
  if (batchId) {
    where.push("batch_id = ?");
    binds.push(batchId);
  }

  const whereSql = where.length > 0 ? `WHERE ${where.join(" AND ")}` : "";
  const rows = await c.env.DB.prepare(
    `SELECT * FROM licenses ${whereSql} ORDER BY created_at DESC LIMIT 10000`
  )
    .bind(...binds)
    .all<LicenseRow>();

  const header = [
    "id",
    "batch_id",
    "code_masked",
    "license_type",
    "duration_days",
    "status",
    "bound_device_id",
    "activated_at",
    "expires_at",
    "license_version",
    "rebind_count",
    "created_at",
  ].join(",");

  const lines = [header];
  for (const r of rows.results) {
    const m = toMaskedLicense(r);
    lines.push(
      [
        csvEscape(m.id),
        csvEscape(m.batch_id),
        csvEscape(m.code_masked),
        csvEscape(m.license_type),
        csvEscape(m.duration_days),
        csvEscape(m.status),
        csvEscape(m.bound_device_id),
        csvEscape(m.activated_at),
        csvEscape(m.expires_at),
        csvEscape(m.license_version),
        csvEscape(m.rebind_count),
        csvEscape(m.created_at),
      ].join(",")
    );
  }

  return new Response(lines.join("\r\n") + "\r\n", {
    status: 200,
    headers: {
      "Content-Type": "text/csv; charset=utf-8",
      "Content-Disposition": 'attachment; filename="licenses-export.csv"',
    },
  });
});

adminRoutes.get("/licenses", async (c) => {
  const { page, pageSize, offset } = parsePagination(
    c.req.query("page"),
    c.req.query("page_size")
  );
  const status = c.req.query("status")?.trim();
  const batchId = c.req.query("batch_id")?.trim();
  const q = c.req.query("q")?.trim();

  const where: string[] = [];
  const binds: unknown[] = [];
  if (status) {
    where.push("status = ?");
    binds.push(status);
  }
  if (batchId) {
    where.push("batch_id = ?");
    binds.push(batchId);
  }
  if (q) {
    where.push("(id LIKE ? OR code_prefix LIKE ? OR bound_device_id LIKE ?)");
    const like = `%${q}%`;
    binds.push(like, like, like);
  }
  const whereSql = where.length > 0 ? `WHERE ${where.join(" AND ")}` : "";

  const totalRow = await c.env.DB.prepare(
    `SELECT COUNT(*) AS cnt FROM licenses ${whereSql}`
  )
    .bind(...binds)
    .first<{ cnt: number }>();

  const rows = await c.env.DB.prepare(
    `SELECT * FROM licenses ${whereSql} ORDER BY created_at DESC LIMIT ? OFFSET ?`
  )
    .bind(...binds, pageSize, offset)
    .all<LicenseRow>();

  return c.json({
    items: rows.results.map(toMaskedLicense),
    total: totalRow?.cnt ?? 0,
    page,
    page_size: pageSize,
  });
});

adminRoutes.post("/licenses/:id/revoke", async (c) => {
  const auth = c.get("adminAuth")!;
  const id = c.req.param("id");
  const body = (await c.req.json<{ reason?: unknown }>().catch(() => ({}))) as {
    reason?: unknown;
  };
  const reason = typeof body.reason === "string" ? body.reason.trim().slice(0, 300) : "";

  const existing = await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
    .bind(id)
    .first<LicenseRow>();
  if (!existing) {
    return c.json({ code: "LICENSE_NOT_FOUND", message: "授权不存在" }, 404);
  }

  const nowIso = new Date().toISOString();
  const ipHash = c.get("ipHash") ?? (await hashIpAddress(getClientIp(c)));
  const stmts: D1PreparedStatement[] = [
    c.env.DB.prepare(
      `UPDATE licenses
       SET status = 'revoked', license_version = license_version + 1, updated_at = ?
       WHERE id = ?`
    ).bind(nowIso, id),
  ];

  if (existing.bound_device_id) {
    stmts.push(
      c.env.DB.prepare(
        `INSERT INTO activations (id, license_id, device_id, action, ip_hash, app_version, created_at)
         VALUES (?, ?, ?, 'revoke', ?, 'admin', ?)`
      ).bind(crypto.randomUUID(), id, existing.bound_device_id, ipHash, nowIso)
    );
  }
  await c.env.DB.batch(stmts);

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.license_revoke",
    targetType: "license",
    targetId: id,
    detail: { previous_status: existing.status, reason },
  });

  const updated = (await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
    .bind(id)
    .first<LicenseRow>())!;
  return c.json({ license: toMaskedLicense(updated) });
});

adminRoutes.post("/licenses/:id/extend", async (c) => {
  const auth = c.get("adminAuth")!;
  const id = c.req.param("id");
  let body: { days?: unknown; reason?: unknown };
  try {
    body = await c.req.json<typeof body>();
  } catch {
    return c.json({ code: "INVALID_JSON", message: "请求体必须是合法 JSON" }, 400);
  }

  const days = Number(body.days);
  if (!Number.isInteger(days) || days < 1 || days > 3650) {
    return c.json({ code: "INVALID_DAYS", message: "days 必须为 1-3650 整数" }, 400);
  }
  const reason = typeof body.reason === "string" ? body.reason.trim().slice(0, 300) : "";

  const existing = await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
    .bind(id)
    .first<LicenseRow>();
  if (!existing) {
    return c.json({ code: "LICENSE_NOT_FOUND", message: "授权不存在" }, 404);
  }
  if (existing.license_type === "permanent") {
    return c.json({ code: "CANNOT_EXTEND_PERMANENT", message: "永久授权无需延期" }, 400);
  }
  if (existing.status === "revoked") {
    return c.json({ code: "LICENSE_REVOKED", message: "已撤销授权不可延期" }, 400);
  }

  const nowMs = Date.now();
  const nowIso = new Date(nowMs).toISOString();
  const ipHash = c.get("ipHash") ?? (await hashIpAddress(getClientIp(c)));

  let newExpiresAt = existing.expires_at;
  let newDurationDays = existing.duration_days;
  let newStatus = existing.status;

  if (existing.status === "unused") {
    newDurationDays = (existing.duration_days ?? 0) + days;
  } else {
    const baseMs =
      existing.expires_at && Date.parse(existing.expires_at) > nowMs
        ? Date.parse(existing.expires_at)
        : nowMs;
    newExpiresAt = new Date(baseMs + days * 86_400_000).toISOString();
    if (existing.status === "expired") {
      newStatus = existing.bound_device_id ? "active" : "unused";
    }
  }

  const stmts: D1PreparedStatement[] = [
    c.env.DB.prepare(
      `UPDATE licenses
       SET status = ?, duration_days = ?, expires_at = ?, license_version = license_version + 1, updated_at = ?
       WHERE id = ?`
    ).bind(newStatus, newDurationDays, newExpiresAt, nowIso, id),
  ];

  if (existing.bound_device_id) {
    stmts.push(
      c.env.DB.prepare(
        `INSERT INTO activations (id, license_id, device_id, action, ip_hash, app_version, created_at)
         VALUES (?, ?, ?, 'extend', ?, 'admin', ?)`
      ).bind(crypto.randomUUID(), id, existing.bound_device_id, ipHash, nowIso)
    );
  }
  await c.env.DB.batch(stmts);

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.license_extend",
    targetType: "license",
    targetId: id,
    detail: { days, new_expires_at: newExpiresAt, reason },
  });

  const updated = (await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
    .bind(id)
    .first<LicenseRow>())!;
  return c.json({ license: toMaskedLicense(updated) });
});

adminRoutes.post("/licenses/:id/disable", async (c) => {
  const auth = c.get("adminAuth")!;
  const id = c.req.param("id");
  const body = (await c.req.json<{ reason?: unknown }>().catch(() => ({}))) as {
    reason?: unknown;
  };
  const reason = typeof body.reason === "string" ? body.reason.trim().slice(0, 300) : "";

  const existing = await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
    .bind(id)
    .first<LicenseRow>();
  if (!existing) {
    return c.json({ code: "LICENSE_NOT_FOUND", message: "授权不存在" }, 404);
  }
  if (existing.status !== "active" && existing.status !== "unused") {
    return c.json(
      { code: "INVALID_STATUS_TRANSITION", message: `状态 ${existing.status} 不可禁用` },
      400
    );
  }

  const nowIso = new Date().toISOString();
  const ipHash = c.get("ipHash") ?? (await hashIpAddress(getClientIp(c)));
  const stmts: D1PreparedStatement[] = [
    c.env.DB.prepare(
      `UPDATE licenses
       SET status = 'disabled', license_version = license_version + 1, updated_at = ?
       WHERE id = ?`
    ).bind(nowIso, id),
  ];

  if (existing.bound_device_id) {
    stmts.push(
      c.env.DB.prepare(
        `INSERT INTO activations (id, license_id, device_id, action, ip_hash, app_version, created_at)
         VALUES (?, ?, ?, 'disable', ?, 'admin', ?)`
      ).bind(crypto.randomUUID(), id, existing.bound_device_id, ipHash, nowIso)
    );
  }
  await c.env.DB.batch(stmts);

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.license_disable",
    targetType: "license",
    targetId: id,
    detail: { previous_status: existing.status, reason },
  });

  const updated = (await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
    .bind(id)
    .first<LicenseRow>())!;
  return c.json({ license: toMaskedLicense(updated) });
});

adminRoutes.post("/licenses/:id/enable", async (c) => {
  const auth = c.get("adminAuth")!;
  const id = c.req.param("id");
  const body = (await c.req.json<{ reason?: unknown }>().catch(() => ({}))) as {
    reason?: unknown;
  };
  const reason = typeof body.reason === "string" ? body.reason.trim().slice(0, 300) : "";

  const existing = await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
    .bind(id)
    .first<LicenseRow>();
  if (!existing) {
    return c.json({ code: "LICENSE_NOT_FOUND", message: "授权不存在" }, 404);
  }
  if (existing.status !== "disabled") {
    return c.json(
      { code: "INVALID_STATUS_TRANSITION", message: `仅 disabled 状态可启用 (当前 ${existing.status})` },
      400
    );
  }

  const nowIso = new Date().toISOString();
  const ipHash = c.get("ipHash") ?? (await hashIpAddress(getClientIp(c)));
  let restoredStatus: LicenseStatus = existing.bound_device_id || existing.activated_at ? "active" : "unused";
  if (existing.expires_at && existing.expires_at <= nowIso) {
    restoredStatus = "expired";
  }

  const stmts: D1PreparedStatement[] = [
    c.env.DB.prepare(
      `UPDATE licenses
       SET status = ?, license_version = license_version + 1, updated_at = ?
       WHERE id = ?`
    ).bind(restoredStatus, nowIso, id),
  ];

  if (existing.bound_device_id) {
    stmts.push(
      c.env.DB.prepare(
        `INSERT INTO activations (id, license_id, device_id, action, ip_hash, app_version, created_at)
         VALUES (?, ?, ?, 'enable', ?, 'admin', ?)`
      ).bind(crypto.randomUUID(), id, existing.bound_device_id, ipHash, nowIso)
    );
  }
  await c.env.DB.batch(stmts);

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.license_enable",
    targetType: "license",
    targetId: id,
    detail: { restored_status: restoredStatus, reason },
  });

  const updated = (await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
    .bind(id)
    .first<LicenseRow>())!;
  return c.json({ license: toMaskedLicense(updated) });
});

adminRoutes.post("/licenses/:id/rebind", async (c) => {
  const auth = c.get("adminAuth")!;
  const id = c.req.param("id");
  const body = (await c.req.json<{ reason?: unknown }>().catch(() => ({}))) as {
    reason?: unknown;
  };
  const reason = typeof body.reason === "string" ? body.reason.trim().slice(0, 300) : "";

  const existing = await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
    .bind(id)
    .first<LicenseRow>();
  if (!existing) {
    return c.json({ code: "LICENSE_NOT_FOUND", message: "授权不存在" }, 404);
  }
  if (existing.status !== "active") {
    return c.json(
      { code: "INVALID_STATUS_TRANSITION", message: "仅 active 状态的授权支持释放换绑" },
      400
    );
  }

  const nowIso = new Date().toISOString();
  const ipHash = c.get("ipHash") ?? (await hashIpAddress(getClientIp(c)));
  const stmts: D1PreparedStatement[] = [
    c.env.DB.prepare(
      `UPDATE licenses
       SET bound_device_id = NULL,
           license_version = license_version + 1,
           rebind_count = rebind_count + 1,
           updated_at = ?
       WHERE id = ?`
    ).bind(nowIso, id),
  ];

  if (existing.bound_device_id) {
    stmts.push(
      c.env.DB.prepare(
        `INSERT INTO activations (id, license_id, device_id, action, ip_hash, app_version, created_at)
         VALUES (?, ?, ?, 'rebind', ?, 'admin', ?)`
      ).bind(crypto.randomUUID(), id, existing.bound_device_id, ipHash, nowIso)
    );
  }
  await c.env.DB.batch(stmts);

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.license_rebind",
    targetType: "license",
    targetId: id,
    detail: { previous_device_id: existing.bound_device_id, reason },
  });

  const updated = (await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
    .bind(id)
    .first<LicenseRow>())!;
  return c.json({ license: toMaskedLicense(updated) });
});

// ----------------------------------------------------------------------------
// Activations & Devices
// ----------------------------------------------------------------------------
adminRoutes.get("/activations", async (c) => {
  const { page, pageSize, offset } = parsePagination(
    c.req.query("page"),
    c.req.query("page_size")
  );
  const licenseId = c.req.query("license_id")?.trim();
  const deviceId = c.req.query("device_id")?.trim();
  const action = c.req.query("action")?.trim();

  const where: string[] = [];
  const binds: unknown[] = [];
  if (licenseId) {
    where.push("license_id = ?");
    binds.push(licenseId);
  }
  if (deviceId) {
    where.push("device_id = ?");
    binds.push(deviceId);
  }
  if (action) {
    where.push("action = ?");
    binds.push(action);
  }
  const whereSql = where.length > 0 ? `WHERE ${where.join(" AND ")}` : "";

  const totalRow = await c.env.DB.prepare(
    `SELECT COUNT(*) AS cnt FROM activations ${whereSql}`
  )
    .bind(...binds)
    .first<{ cnt: number }>();

  const rows = await c.env.DB.prepare(
    `SELECT * FROM activations ${whereSql} ORDER BY created_at DESC LIMIT ? OFFSET ?`
  )
    .bind(...binds, pageSize, offset)
    .all<ActivationRow>();

  return c.json({
    items: rows.results,
    total: totalRow?.cnt ?? 0,
    page,
    page_size: pageSize,
  });
});

adminRoutes.get("/devices", async (c) => {
  const { page, pageSize, offset } = parsePagination(
    c.req.query("page"),
    c.req.query("page_size")
  );
  const status = c.req.query("status")?.trim();

  const whereSql = status ? "WHERE status = ?" : "";
  const binds = status ? [status] : [];

  const totalRow = await c.env.DB.prepare(
    `SELECT COUNT(*) AS cnt FROM devices ${whereSql}`
  )
    .bind(...binds)
    .first<{ cnt: number }>();

  const rows = await c.env.DB.prepare(
    `SELECT * FROM devices ${whereSql} ORDER BY last_seen_at DESC LIMIT ? OFFSET ?`
  )
    .bind(...binds, pageSize, offset)
    .all<DeviceRow>();

  return c.json({
    items: rows.results,
    total: totalRow?.cnt ?? 0,
    page,
    page_size: pageSize,
  });
});

adminRoutes.post("/devices/:id/revoke", async (c) => {
  const auth = c.get("adminAuth")!;
  const id = c.req.param("id");
  const body = (await c.req.json<{ reason?: unknown }>().catch(() => ({}))) as {
    reason?: unknown;
  };
  const reason = typeof body.reason === "string" ? body.reason.trim().slice(0, 300) : "";

  const existing = await c.env.DB.prepare("SELECT * FROM devices WHERE id = ?")
    .bind(id)
    .first<DeviceRow>();
  if (!existing) {
    return c.json({ code: "DEVICE_NOT_FOUND", message: "设备不存在" }, 404);
  }

  const nowIso = new Date().toISOString();
  await c.env.DB.batch([
    c.env.DB.prepare("UPDATE devices SET status = 'revoked' WHERE id = ?").bind(id),
    c.env.DB.prepare(
      "UPDATE licenses SET license_version = license_version + 1, updated_at = ? WHERE bound_device_id = ? AND status = 'active'"
    ).bind(nowIso, id),
  ]);

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.device_revoke",
    targetType: "device",
    targetId: id,
    detail: { reason },
  });

  const updated = (await c.env.DB.prepare("SELECT * FROM devices WHERE id = ?")
    .bind(id)
    .first<DeviceRow>())!;
  return c.json({ device: updated });
});

// ----------------------------------------------------------------------------
// Audit Logs & API Metrics
// ----------------------------------------------------------------------------
adminRoutes.get("/audit-logs", async (c) => {
  const { page, pageSize, offset } = parsePagination(
    c.req.query("page"),
    c.req.query("page_size")
  );
  const action = c.req.query("action")?.trim();
  const actorType = c.req.query("actor_type")?.trim();

  const where: string[] = [];
  const binds: unknown[] = [];
  if (action) {
    where.push("action = ?");
    binds.push(action);
  }
  if (actorType) {
    where.push("actor_type = ?");
    binds.push(actorType);
  }
  const whereSql = where.length > 0 ? `WHERE ${where.join(" AND ")}` : "";

  const totalRow = await c.env.DB.prepare(
    `SELECT COUNT(*) AS cnt FROM audit_logs ${whereSql}`
  )
    .bind(...binds)
    .first<{ cnt: number }>();

  const rows = await c.env.DB.prepare(
    `SELECT * FROM audit_logs ${whereSql} ORDER BY created_at DESC LIMIT ? OFFSET ?`
  )
    .bind(...binds, pageSize, offset)
    .all<AuditLogRow>();

  return c.json({
    items: rows.results,
    total: totalRow?.cnt ?? 0,
    page,
    page_size: pageSize,
  });
});

adminRoutes.get("/metrics", async (c) => {
  const rawHours = Number(c.req.query("hours") ?? 24);
  const hours = Number.isInteger(rawHours) && rawHours >= 1 ? Math.min(rawHours, 168) : 24;
  const cutoff =
    new Date(Date.now() - hours * 3600 * 1000).toISOString().slice(0, 13) + ":00:00Z";

  const rows = await c.env.DB.prepare(
    `SELECT * FROM api_metrics WHERE bucket_hour >= ? ORDER BY bucket_hour DESC, route ASC`
  )
    .bind(cutoff)
    .all<ApiMetricRow>();

  let total_requests = 0;
  const by_status: Record<string, number> = {};
  const by_route: Record<string, number> = {};

  for (const r of rows.results) {
    total_requests += r.count;
    const statusKey = String(r.status_code);
    by_status[statusKey] = (by_status[statusKey] ?? 0) + r.count;
    by_route[r.route] = (by_route[r.route] ?? 0) + r.count;
  }

  return c.json({
    items: rows.results,
    summary: {
      total_requests,
      by_status,
      by_route,
    },
  });
});

// ----------------------------------------------------------------------------
// App Releases (Immutable Offline-Signed Manifests)
// ----------------------------------------------------------------------------
adminRoutes.get("/releases", async (c) => {
  const { page, pageSize, offset } = parsePagination(
    c.req.query("page"),
    c.req.query("page_size")
  );
  const channel = c.req.query("channel")?.trim();
  const whereSql = channel ? "WHERE channel = ?" : "";
  const binds = channel ? [channel] : [];

  const totalRow = await c.env.DB.prepare(
    `SELECT COUNT(*) AS cnt FROM app_releases ${whereSql}`
  )
    .bind(...binds)
    .first<{ cnt: number }>();

  const rows = await c.env.DB.prepare(
    `SELECT * FROM app_releases ${whereSql} ORDER BY version_code DESC, created_at DESC LIMIT ? OFFSET ?`
  )
    .bind(...binds, pageSize, offset)
    .all<AppReleaseRow>();

  return c.json({
    items: rows.results,
    total: totalRow?.cnt ?? 0,
    page,
    page_size: pageSize,
  });
});

adminRoutes.post("/releases", async (c) => {
  const auth = c.get("adminAuth")!;
  let body: {
    version?: unknown;
    version_code?: unknown;
    channel?: unknown;
    download_url?: unknown;
    sha256?: unknown;
    size_bytes?: unknown;
    min_supported_version_code?: unknown;
    changelog_md?: unknown;
    manifest_payload_json?: unknown;
    manifest_signature_b64?: unknown;
  };
  try {
    body = await c.req.json<typeof body>();
  } catch {
    return c.json({ code: "INVALID_JSON", message: "请求体必须是合法 JSON" }, 400);
  }

  const version = typeof body.version === "string" ? body.version.trim() : "";
  const versionCode = Number(body.version_code);
  const channel = body.channel === "stable" || body.channel === "beta" ? body.channel : null;
  const downloadUrl = typeof body.download_url === "string" ? body.download_url.trim() : "";
  const sha256 = typeof body.sha256 === "string" ? body.sha256.trim().toLowerCase() : "";
  const sizeBytes = Number(body.size_bytes);
  const minSupportedVersionCode =
    body.min_supported_version_code === undefined
      ? 1
      : Number(body.min_supported_version_code);
  const changelogMd = typeof body.changelog_md === "string" ? body.changelog_md : "";
  const manifestPayloadJson =
    typeof body.manifest_payload_json === "string" ? body.manifest_payload_json : "";
  const manifestSignatureB64 =
    typeof body.manifest_signature_b64 === "string"
      ? body.manifest_signature_b64.trim()
      : "";

  if (!version || !Number.isInteger(versionCode) || versionCode < 1 || !channel) {
    return c.json({ code: "INVALID_RELEASE_META", message: "版本或渠道参数无效" }, 400);
  }
  if (!/^https?:\/\/.+/.test(downloadUrl)) {
    return c.json({ code: "INVALID_DOWNLOAD_URL", message: "下载地址格式无效" }, 400);
  }
  if (!/^[0-9a-f]{64}$/.test(sha256)) {
    return c.json({ code: "INVALID_SHA256", message: "sha256 必须为 64 位十六进制" }, 400);
  }
  if (!Number.isInteger(sizeBytes) || sizeBytes <= 0) {
    return c.json({ code: "INVALID_SIZE_BYTES", message: "size_bytes 必须为正整数" }, 400);
  }
  if (!Number.isInteger(minSupportedVersionCode) || minSupportedVersionCode < 1) {
    return c.json(
      { code: "INVALID_MIN_SUPPORTED_VERSION", message: "min_supported_version_code 无效" },
      400
    );
  }
  if (!isValidB64urlNoPad(manifestSignatureB64, 64)) {
    return c.json(
      { code: "INVALID_SIGNATURE", message: "manifest_signature_b64 必须为 64B Base64url 无填充签名" },
      400
    );
  }

  let parsedPayload: Record<string, unknown>;
  try {
    parsedPayload = JSON.parse(manifestPayloadJson) as Record<string, unknown>;
  } catch {
    return c.json(
      { code: "INVALID_MANIFEST_JSON", message: "manifest_payload_json 不是合法 JSON" },
      400
    );
  }

  if (
    parsedPayload.version !== version ||
    parsedPayload.version_code !== versionCode ||
    parsedPayload.channel !== channel ||
    parsedPayload.sha256 !== sha256 ||
    parsedPayload.size_bytes !== sizeBytes ||
    parsedPayload.download_url !== downloadUrl
  ) {
    return c.json(
      {
        code: "MANIFEST_MISMATCH",
        message: "manifest_payload_json 字段与发布元数据不一致",
      },
      400
    );
  }

  const release: AppReleaseRow = {
    id: crypto.randomUUID(),
    version,
    version_code: versionCode,
    channel,
    download_url: downloadUrl,
    sha256,
    size_bytes: sizeBytes,
    min_supported_version_code: minSupportedVersionCode,
    changelog_md: changelogMd,
    manifest_payload_json: manifestPayloadJson,
    manifest_signature_b64: manifestSignatureB64,
    is_published: 0,
    published_at: null,
    created_at: new Date().toISOString(),
  };

  try {
    await c.env.DB.prepare(
      `INSERT INTO app_releases (id, version, version_code, channel, download_url, sha256, size_bytes, min_supported_version_code, changelog_md, manifest_payload_json, manifest_signature_b64, is_published, published_at, created_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 0, NULL, ?)`
    )
      .bind(
        release.id,
        release.version,
        release.version_code,
        release.channel,
        release.download_url,
        release.sha256,
        release.size_bytes,
        release.min_supported_version_code,
        release.changelog_md,
        release.manifest_payload_json,
        release.manifest_signature_b64,
        release.created_at
      )
      .run();
  } catch (err) {
    return c.json(
      { code: "RELEASE_CONFLICT", message: `发布版本已存在或冲突: ${String(err)}` },
      409
    );
  }

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.release_create",
    targetType: "app_release",
    targetId: release.id,
    detail: { channel, version, version_code: versionCode },
  });

  return c.json({ release }, 201);
});

adminRoutes.post("/releases/:id/publish", async (c) => {
  const auth = c.get("adminAuth")!;
  const id = c.req.param("id");
  const existing = await c.env.DB.prepare("SELECT * FROM app_releases WHERE id = ?")
    .bind(id)
    .first<AppReleaseRow>();
  if (!existing) {
    return c.json({ code: "RELEASE_NOT_FOUND", message: "版本记录不存在" }, 404);
  }

  const publishedAt = existing.published_at ?? new Date().toISOString();
  // Immutability guarantee: ONLY flip is_published=1 and published_at; never mutate manifest_payload_json
  await c.env.DB.prepare(
    "UPDATE app_releases SET is_published = 1, published_at = ? WHERE id = ?"
  )
    .bind(publishedAt, id)
    .run();

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.release_publish",
    targetType: "app_release",
    targetId: id,
    detail: { channel: existing.channel, version: existing.version },
  });

  const updated = (await c.env.DB.prepare("SELECT * FROM app_releases WHERE id = ?")
    .bind(id)
    .first<AppReleaseRow>())!;
  return c.json({ release: updated });
});

// ----------------------------------------------------------------------------
// Terms Management (Server-Side Ed25519 Signing at Publish Time)
// ----------------------------------------------------------------------------
adminRoutes.get("/terms", async (c) => {
  const { page, pageSize, offset } = parsePagination(
    c.req.query("page"),
    c.req.query("page_size")
  );
  const status = c.req.query("status")?.trim();
  const whereSql = status ? "WHERE status = ?" : "";
  const binds = status ? [status] : [];

  const totalRow = await c.env.DB.prepare(
    `SELECT COUNT(*) AS cnt FROM terms_versions ${whereSql}`
  )
    .bind(...binds)
    .first<{ cnt: number }>();

  const rows = await c.env.DB.prepare(
    `SELECT * FROM terms_versions ${whereSql} ORDER BY version_code DESC, created_at DESC LIMIT ? OFFSET ?`
  )
    .bind(...binds, pageSize, offset)
    .all<TermsVersionRow>();

  return c.json({
    items: rows.results,
    total: totalRow?.cnt ?? 0,
    page,
    page_size: pageSize,
  });
});

adminRoutes.post("/terms", async (c) => {
  const auth = c.get("adminAuth")!;
  let body: {
    version?: unknown;
    version_code?: unknown;
    title?: unknown;
    content_text?: unknown;
    effective_at?: unknown;
  };
  try {
    body = await c.req.json<typeof body>();
  } catch {
    return c.json({ code: "INVALID_JSON", message: "请求体必须是合法 JSON" }, 400);
  }

  const version = typeof body.version === "string" ? body.version.trim() : "";
  const versionCode = Number(body.version_code);
  const title = typeof body.title === "string" ? body.title.trim() : "";
  const contentText = typeof body.content_text === "string" ? body.content_text : "";
  const effectiveAt =
    typeof body.effective_at === "string" && body.effective_at.trim()
      ? body.effective_at.trim()
      : new Date().toISOString();

  if (!version || !Number.isInteger(versionCode) || versionCode < 1 || !title || !contentText) {
    return c.json(
      { code: "INVALID_TERMS", message: "条款 version、version_code、title 与 content_text 必填" },
      400
    );
  }
  if (!Number.isFinite(Date.parse(effectiveAt))) {
    return c.json({ code: "INVALID_EFFECTIVE_AT", message: "effective_at 日期格式无效" }, 400);
  }

  const contentSha256 = await sha256Hex(contentText);
  const terms: TermsVersionRow = {
    id: crypto.randomUUID(),
    version,
    version_code: versionCode,
    title,
    content_text: contentText,
    content_sha256: contentSha256,
    effective_at: effectiveAt,
    status: "draft",
    signature_b64: "",
    published_at: null,
    created_at: new Date().toISOString(),
  };

  try {
    await c.env.DB.prepare(
      `INSERT INTO terms_versions (id, version, version_code, title, content_text, content_sha256, effective_at, status, signature_b64, published_at, created_at)
       VALUES (?, ?, ?, ?, ?, ?, ?, 'draft', '', NULL, ?)`
    )
      .bind(
        terms.id,
        terms.version,
        terms.version_code,
        terms.title,
        terms.content_text,
        terms.content_sha256,
        terms.effective_at,
        terms.created_at
      )
      .run();
  } catch (err) {
    return c.json(
      { code: "TERMS_CONFLICT", message: `条款版本号冲突: ${String(err)}` },
      409
    );
  }

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.terms_create",
    targetType: "terms_version",
    targetId: terms.id,
    detail: { version, version_code: versionCode },
  });

  return c.json({ terms }, 201);
});

adminRoutes.post("/terms/:id/publish", async (c) => {
  const auth = c.get("adminAuth")!;
  const id = c.req.param("id");
  const existing = await c.env.DB.prepare("SELECT * FROM terms_versions WHERE id = ?")
    .bind(id)
    .first<TermsVersionRow>();
  if (!existing) {
    return c.json({ code: "TERMS_NOT_FOUND", message: "条款版本不存在" }, 404);
  }

  const publishedAt = new Date().toISOString();
  const contentSha256 = await sha256Hex(existing.content_text);
  const signed = await signTermsManifest(c.env.TERMS_SIGNING_PRIVATE_KEY_PKCS8_B64, {
    schema_version: 1,
    version: existing.version,
    version_code: existing.version_code,
    title: existing.title,
    content_text: existing.content_text,
    content_sha256: contentSha256,
    effective_at: existing.effective_at,
    published_at: publishedAt,
  });

  await c.env.DB.batch([
    c.env.DB.prepare(
      "UPDATE terms_versions SET status = 'archived' WHERE status = 'published' AND id != ?"
    ).bind(id),
    c.env.DB.prepare(
      `UPDATE terms_versions
       SET status = 'published', content_sha256 = ?, signature_b64 = ?, published_at = ?
       WHERE id = ?`
    ).bind(contentSha256, signed.signature_b64, publishedAt, id),
  ]);

  await writeAuditLog(c, {
    actorType: "admin",
    actorId: auth.admin.id,
    action: "admin.terms_publish",
    targetType: "terms_version",
    targetId: id,
    detail: { version: existing.version, version_code: existing.version_code },
  });

  const updated = (await c.env.DB.prepare("SELECT * FROM terms_versions WHERE id = ?")
    .bind(id)
    .first<TermsVersionRow>())!;
  return c.json({ terms: updated });
});
