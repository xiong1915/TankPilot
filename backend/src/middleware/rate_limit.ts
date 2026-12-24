import type { Context, MiddlewareHandler } from "hono";
import type { AppVariables, Env } from "../types.js";
import { hashIpAddress } from "../crypto.js";

export interface RateLimitResult {
  allowed: boolean;
  count: number;
  limit: number;
  resetAt: number;
  retryAfterSeconds: number;
}

export function getClientIp(c: Context<{ Bindings: Env; Variables: AppVariables }>): string {
  const cfIp = c.req.header("CF-Connecting-IP");
  if (cfIp && cfIp.trim()) {
    return cfIp.trim();
  }
  const xff = c.req.header("X-Forwarded-For");
  if (xff && xff.trim()) {
    return xff.split(",")[0]!.trim();
  }
  return "127.0.0.1";
}

export async function consumeRateLimit(
  db: D1Database,
  bucketKey: string,
  limit: number,
  windowSeconds: number,
  nowSec = Math.floor(Date.now() / 1000)
): Promise<RateLimitResult> {
  const nextResetAt = nowSec + windowSeconds;
  const row = await db
    .prepare(
      `INSERT INTO rate_limit_buckets (bucket_key, count, reset_at)
       VALUES (?, 1, ?)
       ON CONFLICT(bucket_key) DO UPDATE SET
         count = CASE WHEN rate_limit_buckets.reset_at <= ? THEN 1 ELSE rate_limit_buckets.count + 1 END,
         reset_at = CASE WHEN rate_limit_buckets.reset_at <= ? THEN ? ELSE rate_limit_buckets.reset_at END
       RETURNING count, reset_at`
    )
    .bind(bucketKey, nextResetAt, nowSec, nowSec, nextResetAt)
    .first<{ count: number; reset_at: number }>();

  // Opportunistic cleanup of stale buckets older than 1 hour
  if (Math.random() < 0.05) {
    await db
      .prepare("DELETE FROM rate_limit_buckets WHERE reset_at < ?")
      .bind(nowSec - 3600)
      .run();
  }

  const count = row?.count ?? 1;
  const resetAt = row?.reset_at ?? nextResetAt;
  const retryAfterSeconds = Math.max(1, resetAt - nowSec);
  return {
    allowed: count <= limit,
    count,
    limit,
    resetAt,
    retryAfterSeconds,
  };
}

export function createIpRateLimitMiddleware(
  prefix: string,
  limit: number,
  windowSeconds: number
): MiddlewareHandler<{ Bindings: Env; Variables: AppVariables }> {
  return async (c, next) => {
    const ipHash = await hashIpAddress(getClientIp(c));
    c.set("ipHash", ipHash);
    const result = await consumeRateLimit(c.env.DB, `${prefix}:${ipHash}`, limit, windowSeconds);
    c.header("X-RateLimit-Limit", String(result.limit));
    c.header("X-RateLimit-Remaining", String(Math.max(0, result.limit - result.count)));
    c.header("X-RateLimit-Reset", String(result.resetAt));
    if (!result.allowed) {
      c.header("Retry-After", String(result.retryAfterSeconds));
      return c.json(
        {
          code: "RATE_LIMITED",
          message: "请求过于频繁，请稍后再试",
          retry_after_seconds: result.retryAfterSeconds,
        },
        429
      );
    }
    await next();
  };
}
