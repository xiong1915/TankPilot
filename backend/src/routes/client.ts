import { Hono } from "hono";
import type {
  AppReleaseRow,
  AppVariables,
  DeviceRow,
  Env,
  LicenseRow,
  LicenseType,
  SignedLicenseCredential,
  TermsVersionRow,
} from "../types.js";
import {
  canonicalizeActivationCode,
  hmacSha256Hex,
  signLicenseCredential,
} from "../crypto.js";
import { clientPopMiddleware } from "../middleware/client_pop.js";
import { createIpRateLimitMiddleware, getClientIp } from "../middleware/rate_limit.js";
import { writeAuditLog } from "../middleware/auth.js";
import { hashIpAddress } from "../crypto.js";

const TYPE_DEFAULT_DAYS: Record<Exclude<LicenseType, "permanent" | "custom">, number> = {
  day: 1,
  week: 7,
  month: 30,
  quarter: 90,
  year: 365,
};

function computeExpiresAtIso(
  licenseType: LicenseType,
  durationDays: number | null,
  nowDate: Date
): string | null {
  if (licenseType === "permanent") {
    return null;
  }
  const days =
    durationDays ??
    (licenseType === "custom" ? 30 : TYPE_DEFAULT_DAYS[licenseType]);
  return new Date(nowDate.getTime() + days * 86_400_000).toISOString();
}

export async function buildSignedCredential(
  env: Env,
  license: LicenseRow,
  deviceId: string,
  devicePublicKeySha256: string,
  nowDate: Date
): Promise<SignedLicenseCredential> {
  const serverTime = nowDate.toISOString();
  const maxOfflineMs = nowDate.getTime() + 24 * 3600 * 1000;
  let offlineGraceMs = maxOfflineMs;
  if (license.expires_at) {
    const expMs = Date.parse(license.expires_at);
    if (Number.isFinite(expMs)) {
      offlineGraceMs = Math.min(maxOfflineMs, expMs);
    }
  }

  return signLicenseCredential(env.LICENSE_SIGNING_PRIVATE_KEY_PKCS8_B64, {
    schema_version: 1,
    env: env.ENVIRONMENT ?? "dev",
    license_id: license.id,
    device_id: deviceId,
    device_public_key_sha256: devicePublicKeySha256,
    license_type: license.license_type,
    issued_at: serverTime,
    server_time: serverTime,
    expires_at: license.expires_at,
    offline_grace_until: new Date(offlineGraceMs).toISOString(),
    license_version: license.license_version,
    status: license.status,
  });
}

async function upsertActiveDevice(
  db: D1Database,
  params: {
    id: string;
    fingerprintHash: string;
    publicKeyB64: string;
    label: string;
    nowIso: string;
  }
): Promise<boolean> {
  const existing = await db
    .prepare("SELECT status FROM devices WHERE id = ?")
    .bind(params.id)
    .first<{ status: string }>();

  if (existing) {
    if (existing.status === "revoked") {
      return false;
    }
    await db
      .prepare(
        "UPDATE devices SET device_fingerprint_hash = ?, device_label = ?, last_seen_at = ? WHERE id = ?"
      )
      .bind(params.fingerprintHash, params.label, params.nowIso, params.id)
      .run();
    return true;
  }

  await db
    .prepare(
      `INSERT INTO devices (id, device_fingerprint_hash, device_public_key_b64, device_label, status, first_seen_at, last_seen_at)
       VALUES (?, ?, ?, ?, 'active', ?, ?)`
    )
    .bind(
      params.id,
      params.fingerprintHash,
      params.publicKeyB64,
      params.label,
      params.nowIso,
      params.nowIso
    )
    .run();
  return true;
}

export const clientRoutes = new Hono<{ Bindings: Env; Variables: AppVariables }>();

clientRoutes.post(
  "/activate",
  createIpRateLimitMiddleware("activate", 10, 60),
  clientPopMiddleware,
  async (c) => {
    const pop = c.get("pop")!;
    let body: {
      activation_code?: unknown;
      device_fingerprint_hash?: unknown;
      device_label?: unknown;
      app_version?: unknown;
    };
    try {
      body = JSON.parse(pop.rawBody) as typeof body;
    } catch {
      return c.json({ code: "INVALID_JSON", message: "请求体必须是合法 JSON" }, 400);
    }

    if (typeof body.activation_code !== "string") {
      return c.json({ code: "INVALID_ACTIVATION_CODE", message: "缺少激活码" }, 400);
    }
    const canonicalCode = await canonicalizeActivationCode(body.activation_code);
    if (!canonicalCode) {
      return c.json(
        { code: "INVALID_ACTIVATION_CODE", message: "激活码格式或校验码无效" },
        400
      );
    }

    if (
      typeof body.device_fingerprint_hash !== "string" ||
      !/^[0-9a-f]{64}$/i.test(body.device_fingerprint_hash.trim())
    ) {
      return c.json(
        { code: "INVALID_DEVICE_FINGERPRINT", message: "设备指纹摘要格式无效" },
        400
      );
    }

    const fingerprintHash = body.device_fingerprint_hash.trim().toLowerCase();
    const deviceLabel =
      typeof body.device_label === "string"
        ? body.device_label.trim().slice(0, 120)
        : "";
    const appVersion =
      typeof body.app_version === "string" && body.app_version.trim()
        ? body.app_version.trim().slice(0, 64)
        : "unknown";

    const codeHmac = await hmacSha256Hex(c.env.ACTIVATION_CODE_HMAC_KEY, canonicalCode);
    let license = await c.env.DB.prepare("SELECT * FROM licenses WHERE code_hmac = ?")
      .bind(codeHmac)
      .first<LicenseRow>();

    if (!license) {
      return c.json({ code: "LICENSE_NOT_FOUND", message: "激活码不存在" }, 404);
    }

    const nowDate = new Date();
    const nowIso = nowDate.toISOString();
    const ipHash = c.get("ipHash") ?? (await hashIpAddress(getClientIp(c)));

    // Lazy expiration check
    if (
      license.status === "active" &&
      license.expires_at !== null &&
      license.expires_at <= nowIso
    ) {
      await c.env.DB.prepare(
        "UPDATE licenses SET status = 'expired', updated_at = ? WHERE id = ? AND status = 'active'"
      )
        .bind(nowIso, license.id)
        .run();
      license = { ...license, status: "expired", updated_at: nowIso };
    }

    if (license.status === "revoked") {
      return c.json({ code: "LICENSE_REVOKED", message: "激活码已被撤销" }, 403);
    }
    if (license.status === "disabled") {
      return c.json({ code: "LICENSE_DISABLED", message: "激活码已被禁用" }, 403);
    }
    if (license.status === "expired") {
      return c.json({ code: "LICENSE_EXPIRED", message: "授权已过期" }, 403);
    }

    // Branch 1: Fresh activation (`unused`)
    if (license.status === "unused") {
      const deviceOk = await upsertActiveDevice(c.env.DB, {
        id: pop.deviceId,
        fingerprintHash,
        publicKeyB64: pop.devicePublicKeyB64,
        label: deviceLabel,
        nowIso,
      });
      if (!deviceOk) {
        return c.json({ code: "DEVICE_REVOKED", message: "当前设备已被吊销" }, 403);
      }

      const expiresAt = computeExpiresAtIso(
        license.license_type,
        license.duration_days,
        nowDate
      );
      const claim = await c.env.DB.prepare(
        `UPDATE licenses
         SET status = 'active', bound_device_id = ?, activated_at = ?, expires_at = ?, updated_at = ?
         WHERE id = ? AND status = 'unused'`
      )
        .bind(pop.deviceId, nowIso, expiresAt, nowIso, license.id)
        .run();

      if ((claim.meta.changes ?? 0) !== 1) {
        return c.json(
          { code: "LICENSE_ALREADY_BOUND", message: "激活码已被并发核销" },
          409
        );
      }

      await c.env.DB.prepare(
        `INSERT INTO activations (id, license_id, device_id, action, ip_hash, app_version, created_at)
         VALUES (?, ?, ?, 'activate', ?, ?, ?)`
      )
        .bind(crypto.randomUUID(), license.id, pop.deviceId, ipHash, appVersion, nowIso)
        .run();

      await writeAuditLog(c, {
        actorType: "client",
        actorId: pop.deviceId,
        action: "license.activate",
        targetType: "license",
        targetId: license.id,
        detail: { license_type: license.license_type, app_version: appVersion },
      });

      const updated = (await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
        .bind(license.id)
        .first<LicenseRow>())!;
      const credential = await buildSignedCredential(
        c.env,
        updated,
        pop.deviceId,
        pop.devicePublicKeySha256,
        nowDate
      );
      return c.json({ credential }, 200);
    }

    // Branch 2: Controlled rebind open slot (`status = 'active' AND bound_device_id IS NULL`)
    if (license.status === "active" && license.bound_device_id === null) {
      const deviceOk = await upsertActiveDevice(c.env.DB, {
        id: pop.deviceId,
        fingerprintHash,
        publicKeyB64: pop.devicePublicKeyB64,
        label: deviceLabel,
        nowIso,
      });
      if (!deviceOk) {
        return c.json({ code: "DEVICE_REVOKED", message: "当前设备已被吊销" }, 403);
      }

      const claimRebind = await c.env.DB.prepare(
        `UPDATE licenses
         SET bound_device_id = ?, updated_at = ?
         WHERE id = ? AND status = 'active' AND bound_device_id IS NULL`
      )
        .bind(pop.deviceId, nowIso, license.id)
        .run();

      if ((claimRebind.meta.changes ?? 0) !== 1) {
        return c.json(
          { code: "LICENSE_ALREADY_BOUND", message: "换绑槽位已被其他设备占用" },
          409
        );
      }

      await c.env.DB.prepare(
        `INSERT INTO activations (id, license_id, device_id, action, ip_hash, app_version, created_at)
         VALUES (?, ?, ?, 'activate', ?, ?, ?)`
      )
        .bind(crypto.randomUUID(), license.id, pop.deviceId, ipHash, appVersion, nowIso)
        .run();

      await writeAuditLog(c, {
        actorType: "client",
        actorId: pop.deviceId,
        action: "license.rebind_claim",
        targetType: "license",
        targetId: license.id,
        detail: { app_version: appVersion },
      });

      const updated = (await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
        .bind(license.id)
        .first<LicenseRow>())!;
      const credential = await buildSignedCredential(
        c.env,
        updated,
        pop.deviceId,
        pop.devicePublicKeySha256,
        nowDate
      );
      return c.json({ credential }, 200);
    }

    // Branch 3: Same-device idempotent recovery
    if (license.status === "active" && license.bound_device_id === pop.deviceId) {
      const deviceOk = await upsertActiveDevice(c.env.DB, {
        id: pop.deviceId,
        fingerprintHash,
        publicKeyB64: pop.devicePublicKeyB64,
        label: deviceLabel,
        nowIso,
      });
      if (!deviceOk) {
        return c.json({ code: "DEVICE_REVOKED", message: "当前设备已被吊销" }, 403);
      }

      await c.env.DB.prepare(
        `INSERT INTO activations (id, license_id, device_id, action, ip_hash, app_version, created_at)
         VALUES (?, ?, ?, 'idempotent_recover', ?, ?, ?)`
      )
        .bind(crypto.randomUUID(), license.id, pop.deviceId, ipHash, appVersion, nowIso)
        .run();

      const credential = await buildSignedCredential(
        c.env,
        license,
        pop.deviceId,
        pop.devicePublicKeySha256,
        nowDate
      );
      return c.json({ credential }, 200);
    }

    // Branch 4: Different device_id -> Same-machine reinstall recovery or reject
    const oldDevice = await c.env.DB.prepare("SELECT * FROM devices WHERE id = ?")
      .bind(license.bound_device_id)
      .first<DeviceRow>();

    if (!oldDevice || oldDevice.device_fingerprint_hash !== fingerprintHash) {
      return c.json(
        {
          code: "DEVICE_MISMATCH",
          message: "该激活码已绑定其他设备，严禁跨设备共享",
        },
        403
      );
    }

    const thirtyDaysAgoIso = new Date(nowDate.getTime() - 30 * 86_400_000).toISOString();
    const recentRecoveries = await c.env.DB.prepare(
      `SELECT COUNT(*) AS cnt FROM activations
       WHERE license_id = ? AND action = 'reinstall_recover' AND created_at >= ?`
    )
      .bind(license.id, thirtyDaysAgoIso)
      .first<{ cnt: number }>();

    if ((recentRecoveries?.cnt ?? 0) >= 2) {
      return c.json(
        {
          code: "REINSTALL_RECOVERY_CAP_EXCEEDED",
          message: "近 30 天内同机重装恢复次数已达上限 (2 次)，请联系管理员审核换绑",
        },
        403
      );
    }

    const deviceOk = await upsertActiveDevice(c.env.DB, {
      id: pop.deviceId,
      fingerprintHash,
      publicKeyB64: pop.devicePublicKeyB64,
      label: deviceLabel,
      nowIso,
    });
    if (!deviceOk) {
      return c.json({ code: "DEVICE_REVOKED", message: "当前设备已被吊销" }, 403);
    }

    const oldDeviceId = license.bound_device_id;
    const switchRes = await c.env.DB.prepare(
      `UPDATE licenses
       SET bound_device_id = ?, license_version = license_version + 1, updated_at = ?
       WHERE id = ? AND status = 'active' AND bound_device_id = ?`
    )
      .bind(pop.deviceId, nowIso, license.id, oldDeviceId)
      .run();

    if ((switchRes.meta.changes ?? 0) !== 1) {
      return c.json(
        { code: "LICENSE_ALREADY_BOUND", message: "并发重装状态冲突，请重试" },
        409
      );
    }

    await c.env.DB.prepare("UPDATE devices SET status = 'revoked' WHERE id = ?")
      .bind(oldDeviceId)
      .run();

    await c.env.DB.prepare(
      `INSERT INTO activations (id, license_id, device_id, action, ip_hash, app_version, created_at)
       VALUES (?, ?, ?, 'reinstall_recover', ?, ?, ?)`
    )
      .bind(crypto.randomUUID(), license.id, pop.deviceId, ipHash, appVersion, nowIso)
      .run();

    await writeAuditLog(c, {
      actorType: "client",
      actorId: pop.deviceId,
      action: "license.reinstall_recover",
      targetType: "license",
      targetId: license.id,
      detail: { old_device_id: oldDeviceId, app_version: appVersion },
    });

    const updated = (await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
      .bind(license.id)
      .first<LicenseRow>())!;
    const credential = await buildSignedCredential(
      c.env,
      updated,
      pop.deviceId,
      pop.devicePublicKeySha256,
      nowDate
    );
    return c.json({ credential }, 200);
  }
);

clientRoutes.post(
  "/heartbeat",
  createIpRateLimitMiddleware("heartbeat", 60, 60),
  clientPopMiddleware,
  async (c) => {
    const pop = c.get("pop")!;
    let body: { license_id?: unknown; app_version?: unknown };
    try {
      body = JSON.parse(pop.rawBody) as typeof body;
    } catch {
      return c.json({ code: "INVALID_JSON", message: "请求体必须是合法 JSON" }, 400);
    }

    if (typeof body.license_id !== "string" || !body.license_id.trim()) {
      return c.json({ code: "INVALID_REQUEST", message: "缺少 license_id" }, 400);
    }
    const licenseId = body.license_id.trim();

    const device = await c.env.DB.prepare("SELECT * FROM devices WHERE id = ?")
      .bind(pop.deviceId)
      .first<DeviceRow>();
    if (!device) {
      return c.json({ code: "DEVICE_NOT_REGISTERED", message: "设备尚未注册" }, 403);
    }
    if (device.status === "revoked") {
      return c.json({ code: "DEVICE_REVOKED", message: "当前设备已被吊销" }, 403);
    }

    let license = await c.env.DB.prepare("SELECT * FROM licenses WHERE id = ?")
      .bind(licenseId)
      .first<LicenseRow>();
    if (!license) {
      return c.json({ code: "LICENSE_NOT_FOUND", message: "授权记录不存在" }, 404);
    }

    const nowDate = new Date();
    const nowIso = nowDate.toISOString();

    if (
      license.status === "active" &&
      license.expires_at !== null &&
      license.expires_at <= nowIso
    ) {
      await c.env.DB.prepare(
        "UPDATE licenses SET status = 'expired', updated_at = ? WHERE id = ? AND status = 'active'"
      )
        .bind(nowIso, license.id)
        .run();
      license = { ...license, status: "expired", updated_at: nowIso };
    }

    if (license.status === "revoked") {
      return c.json({ code: "LICENSE_REVOKED", message: "授权已被撤销" }, 403);
    }
    if (license.status === "disabled") {
      return c.json({ code: "LICENSE_DISABLED", message: "授权已被禁用" }, 403);
    }
    if (license.status === "expired") {
      return c.json({ code: "LICENSE_EXPIRED", message: "授权已过期" }, 403);
    }
    if (license.status !== "active") {
      return c.json({ code: "LICENSE_NOT_ACTIVE", message: "授权未处于激活状态" }, 403);
    }
    if (license.bound_device_id !== pop.deviceId) {
      return c.json(
        { code: "DEVICE_REBOUND", message: "授权已换绑或解除当前设备绑定" },
        403
      );
    }

    await c.env.DB.prepare("UPDATE devices SET last_seen_at = ? WHERE id = ?")
      .bind(nowIso, pop.deviceId)
      .run();

    const credential = await buildSignedCredential(
      c.env,
      license,
      pop.deviceId,
      pop.devicePublicKeySha256,
      nowDate
    );
    return c.json({ credential }, 200);
  }
);

clientRoutes.get("/terms/latest", async (c) => {
  const row = await c.env.DB.prepare(
    "SELECT * FROM terms_versions WHERE status = 'published' ORDER BY version_code DESC LIMIT 1"
  ).first<TermsVersionRow>();

  if (!row || !row.published_at || !row.signature_b64) {
    return c.json(
      { code: "NO_PUBLISHED_TERMS", message: "暂无已发布的用户条款" },
      404
    );
  }

  return c.json({
    terms_manifest: {
      payload: {
        schema_version: 1,
        version: row.version,
        version_code: row.version_code,
        title: row.title,
        content_text: row.content_text,
        content_sha256: row.content_sha256,
        effective_at: row.effective_at,
        published_at: row.published_at,
      },
      signature_b64: row.signature_b64,
    },
  });
});

clientRoutes.get("/updates/manifest", async (c) => {
  const channel = (c.req.query("channel") ?? "stable").trim().toLowerCase();
  if (channel !== "stable" && channel !== "beta") {
    return c.json(
      { code: "INVALID_CHANNEL", message: "channel 仅支持 stable 或 beta" },
      400
    );
  }

  const row = await c.env.DB.prepare(
    `SELECT * FROM app_releases
     WHERE channel = ? AND is_published = 1
     ORDER BY version_code DESC LIMIT 1`
  )
    .bind(channel)
    .first<AppReleaseRow>();

  if (!row) {
    return c.json(
      { code: "NO_PUBLISHED_RELEASE", message: `渠道 ${channel} 暂无已发布版本` },
      404
    );
  }

  const payload = JSON.parse(row.manifest_payload_json) as Record<string, unknown>;
  return c.json({
    payload,
    signature_b64: row.manifest_signature_b64,
  });
});
