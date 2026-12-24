import type { Context, MiddlewareHandler } from "hono";
import type { AdminSessionRow, AdminUserRow, AppVariables, Env } from "../types.js";
import { b64urlDecode, hashIpAddress, sha256Hex, timingSafeEqualStr } from "../crypto.js";
import { getClientIp } from "./rate_limit.js";

export const ADMIN_SESSION_COOKIE = "tp_admin_session";
export const ADMIN_SESSION_TTL_SECONDS = 8 * 3600; // 8 hours

export function applySecurityHeaders(c: Context): void {
  c.header("X-Content-Type-Options", "nosniff");
  c.header("X-Frame-Options", "DENY");
  c.header("Referrer-Policy", "no-referrer");
  c.header("Cache-Control", "no-store");
  c.header("Content-Security-Policy", "default-src 'self'");
}

export const securityHeadersMiddleware: MiddlewareHandler<{
  Bindings: Env;
  Variables: AppVariables;
}> = async (c, next) => {
  await next();
  applySecurityHeaders(c);
};

export function getCookieValue(cookieHeader: string | undefined, name: string): string | null {
  if (!cookieHeader) {
    return null;
  }
  const parts = cookieHeader.split(";");
  for (const part of parts) {
    const eqIdx = part.indexOf("=");
    if (eqIdx === -1) continue;
    const key = part.slice(0, eqIdx).trim();
    if (key === name) {
      return decodeURIComponent(part.slice(eqIdx + 1).trim());
    }
  }
  return null;
}

export function buildSessionCookieHeader(
  token: string,
  requestUrl: string,
  maxAgeSeconds = ADMIN_SESSION_TTL_SECONDS
): string {
  const isHttps = new URL(requestUrl).protocol === "https:";
  const parts = [
    `${ADMIN_SESSION_COOKIE}=${encodeURIComponent(token)}`,
    "HttpOnly",
    "SameSite=Strict",
    "Path=/",
    `Max-Age=${maxAgeSeconds}`,
  ];
  if (isHttps) {
    parts.push("Secure");
  }
  return parts.join("; ");
}

export function buildClearSessionCookieHeader(requestUrl: string): string {
  const isHttps = new URL(requestUrl).protocol === "https:";
  const parts = [
    `${ADMIN_SESSION_COOKIE}=`,
    "HttpOnly",
    "SameSite=Strict",
    "Path=/",
    "Max-Age=0",
  ];
  if (isHttps) {
    parts.push("Secure");
  }
  return parts.join("; ");
}

async function verifyOptionalCloudflareAccess(
  c: Context<{ Bindings: Env; Variables: AppVariables }>
): Promise<boolean> {
  const teamDomain = c.env.CF_ACCESS_TEAM_DOMAIN?.trim();
  const policyAud = c.env.CF_ACCESS_POLICY_AUD?.trim();
  if (!teamDomain || !policyAud) {
    return true;
  }
  const jwt = c.req.header("Cf-Access-Jwt-Assertion")?.trim();
  if (!jwt) {
    return false;
  }
  const segments = jwt.split(".");
  if (segments.length !== 3) {
    return false;
  }
  try {
    const [headerB64, payloadB64, sigB64] = segments as [string, string, string];
    const header = JSON.parse(new TextDecoder().decode(b64urlDecode(headerB64))) as {
      kid?: string;
      alg?: string;
    };
    const payload = JSON.parse(new TextDecoder().decode(b64urlDecode(payloadB64))) as {
      aud?: string[] | string;
      exp?: number;
      iss?: string;
    };
    const nowSec = Math.floor(Date.now() / 1000);
    if (!payload.exp || payload.exp < nowSec) {
      return false;
    }
    const audList = Array.isArray(payload.aud) ? payload.aud : [payload.aud];
    if (!audList.includes(policyAud)) {
      return false;
    }
    const expectedIss = `https://${teamDomain.replace(/^https?:\/\//, "").replace(/\/+$/, "")}`;
    if (payload.iss && payload.iss !== expectedIss) {
      return false;
    }
    const certsResp = await fetch(`${expectedIss}/cdn-cgi/access/certs`);
    if (!certsResp.ok) {
      return false;
    }
    const jwks = (await certsResp.json()) as {
      keys?: Array<JsonWebKey & { kid?: string }>;
    };
    const jwk = jwks.keys?.find((k) => !header.kid || k.kid === header.kid);
    if (!jwk) {
      return false;
    }
    const cryptoKey = await crypto.subtle.importKey(
      "jwk",
      jwk,
      { name: "RSASSA-PKCS1-v1_5", hash: "SHA-256" },
      false,
      ["verify"]
    );
    const sigBytes = b64urlDecode(sigB64);
    const dataBytes = new TextEncoder().encode(`${headerB64}.${payloadB64}`);
    return await crypto.subtle.verify("RSASSA-PKCS1-v1_5", cryptoKey, sigBytes, dataBytes);
  } catch {
    return false;
  }
}

const TOTP_SETUP_EXEMPT_PATHS = new Set([
  "/api/v1/admin/auth/me",
  "/api/v1/admin/auth/logout",
  "/api/v1/admin/auth/totp/setup",
  "/api/v1/admin/auth/totp/enable",
]);

export const adminAuthMiddleware: MiddlewareHandler<{
  Bindings: Env;
  Variables: AppVariables;
}> = async (c, next) => {
  if (!(await verifyOptionalCloudflareAccess(c))) {
    return c.json(
      {
        code: "CF_ACCESS_DENIED",
        message: "Cloudflare Access 验证失败",
      },
      403
    );
  }

  const rawCookie = c.req.header("Cookie");
  const sessionToken = getCookieValue(rawCookie, ADMIN_SESSION_COOKIE);
  if (!sessionToken) {
    return c.json(
      {
        code: "UNAUTHORIZED",
        message: "未登录或会话无效",
      },
      401
    );
  }

  const tokenHash = await sha256Hex(sessionToken);
  const nowIso = new Date().toISOString();

  type JoinedSession = AdminSessionRow & {
    u_username: string;
    u_role: string;
    u_totp_enabled: number;
    u_is_active: number;
  };

  const row = await c.env.DB.prepare(
    `SELECT s.*, u.username AS u_username, u.role AS u_role,
            u.totp_enabled AS u_totp_enabled, u.is_active AS u_is_active
     FROM admin_sessions s
     JOIN admin_users u ON u.id = s.admin_id
     WHERE s.token_hash = ? AND s.revoked_at IS NULL`
  )
    .bind(tokenHash)
    .first<JoinedSession>();

  if (!row || row.expires_at <= nowIso || row.u_is_active !== 1) {
    return c.json(
      {
        code: "UNAUTHORIZED",
        message: "会话已过期或已注销",
      },
      401
    );
  }

  // CSRF check on all state-changing HTTP methods
  const method = c.req.method.toUpperCase();
  if (method !== "GET" && method !== "HEAD" && method !== "OPTIONS") {
    const csrfHeader = c.req.header("X-CSRF-Token")?.trim() ?? "";
    if (!csrfHeader || !timingSafeEqualStr(csrfHeader, row.csrf_token)) {
      return c.json(
        {
          code: "CSRF_INVALID",
          message: "CSRF Token 缺失或校验失败",
        },
        403
      );
    }
  }

  // TOTP enforcement
  const path = new URL(c.req.url).pathname;
  const requireTotp = (c.env.REQUIRE_ADMIN_TOTP ?? "1") === "1";
  const totpEnabled = row.u_totp_enabled === 1;
  const totpVerified = row.totp_verified === 1;

  if (!TOTP_SETUP_EXEMPT_PATHS.has(path)) {
    if (requireTotp && !totpEnabled) {
      return c.json(
        {
          code: "TOTP_SETUP_REQUIRED",
          message: "管理员必须先绑定并启用 TOTP 双因素认证",
        },
        403
      );
    }
    if (totpEnabled && !totpVerified) {
      return c.json(
        {
          code: "TOTP_REQUIRED",
          message: "当前会话尚未完成 TOTP 验证",
        },
        403
      );
    }
  }

  c.set("adminAuth", {
    admin: {
      id: row.admin_id,
      username: row.u_username,
      role: row.u_role,
      totp_enabled: totpEnabled,
    },
    session: {
      id: row.id,
      csrf_token: row.csrf_token,
      totp_verified: totpVerified,
    },
  });

  await next();
};

const SENSITIVE_KEYS = new Set([
  "password",
  "password_hash",
  "activation_code",
  "code",
  "codes",
  "totp_code",
  "totp_secret",
  "totp_secret_enc",
  "secret_b32",
  "csrf_token",
  "token",
]);

export function sanitizeAuditDetail(value: unknown): unknown {
  if (typeof value === "string") {
    return value.replace(/\bTP-[A-Z0-9-]{8,}\b/gi, "TP-****");
  }
  if (Array.isArray(value)) {
    return value.map(sanitizeAuditDetail);
  }
  if (value !== null && typeof value === "object") {
    const out: Record<string, unknown> = {};
    for (const [k, v] of Object.entries(value)) {
      if (SENSITIVE_KEYS.has(k.toLowerCase())) {
        out[k] = "[REDACTED]";
      } else {
        out[k] = sanitizeAuditDetail(v);
      }
    }
    return out;
  }
  return value;
}

export async function writeAuditLog(
  c: Context<{ Bindings: Env; Variables: AppVariables }>,
  params: {
    actorType: "admin" | "system" | "client";
    actorId: string;
    action: string;
    targetType: string;
    targetId: string;
    detail?: Record<string, unknown>;
  }
): Promise<void> {
  const ipHash = c.get("ipHash") ?? (await hashIpAddress(getClientIp(c)));
  const detailJson = JSON.stringify(sanitizeAuditDetail(params.detail ?? {}));
  await c.env.DB.prepare(
    `INSERT INTO audit_logs (id, actor_type, actor_id, action, target_type, target_id, detail_json, ip_hash, created_at)
     VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)`
  )
    .bind(
      crypto.randomUUID(),
      params.actorType,
      params.actorId,
      params.action,
      params.targetType,
      params.targetId,
      detailJson,
      ipHash,
      new Date().toISOString()
    )
    .run();
}
