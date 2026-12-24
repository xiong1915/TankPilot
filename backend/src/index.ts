import { Hono } from "hono";
import type { AppVariables, Env } from "./types.js";
import { securityHeadersMiddleware, applySecurityHeaders } from "./middleware/auth.js";
import { clientRoutes } from "./routes/client.js";
import { adminRoutes } from "./routes/admin.js";

const UUID_SEGMENT_RE =
  /\/[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}(?=\/|$)/gi;

function normalizeMetricRoute(pathname: string): string {
  return pathname.replace(UUID_SEGMENT_RE, "/:id");
}

function getAllowedOrigins(env: Env): string[] {
  const raw = env.ADMIN_CORS_ORIGIN?.trim() ?? "";
  if (!raw) return [];
  return raw
    .split(",")
    .map((s) => s.trim())
    .filter(Boolean);
}

async function recordApiMetric(
  db: D1Database,
  route: string,
  statusCode: number
): Promise<void> {
  const bucketHour = `${new Date().toISOString().slice(0, 13)}:00:00Z`;
  await db
    .prepare(
      `INSERT INTO api_metrics (bucket_hour, route, status_code, count)
       VALUES (?, ?, ?, 1)
       ON CONFLICT(bucket_hour, route, status_code) DO UPDATE SET
         count = api_metrics.count + 1`
    )
    .bind(bucketHour, route, statusCode)
    .run();
}

export const app = new Hono<{ Bindings: Env; Variables: AppVariables }>();

// Apply security headers to every response
app.use("*", securityHeadersMiddleware);

// Strict CORS for Admin Web Console
app.use("/api/v1/admin/*", async (c, next) => {
  const origin = c.req.header("Origin")?.trim();
  const allowedOrigins = getAllowedOrigins(c.env);
  const isAllowed = Boolean(origin && allowedOrigins.includes(origin));

  if (c.req.method.toUpperCase() === "OPTIONS") {
    const res = new Response(null, { status: 204 });
    if (isAllowed && origin) {
      res.headers.set("Access-Control-Allow-Origin", origin);
      res.headers.set("Access-Control-Allow-Credentials", "true");
      res.headers.set("Access-Control-Allow-Methods", "GET, POST, PUT, PATCH, DELETE, OPTIONS");
      res.headers.set("Access-Control-Allow-Headers", "Content-Type, X-CSRF-Token");
      res.headers.set("Access-Control-Max-Age", "600");
      res.headers.set("Vary", "Origin");
    }
    res.headers.set("X-Content-Type-Options", "nosniff");
    res.headers.set("X-Frame-Options", "DENY");
    res.headers.set("Referrer-Policy", "no-referrer");
    res.headers.set("Cache-Control", "no-store");
    res.headers.set("Content-Security-Policy", "default-src 'self'");
    return res;
  }

  await next();

  if (isAllowed && origin) {
    c.header("Access-Control-Allow-Origin", origin);
    c.header("Access-Control-Allow-Credentials", "true");
    c.header("Vary", "Origin");
  }
});

// API Metrics & Safe Structured Access Logging (suppresses sensitive bodies)
app.use("/api/v1/*", async (c, next) => {
  const startMs = Date.now();
  await next();
  const durationMs = Date.now() - startMs;
  const pathname = new URL(c.req.url).pathname;
  const route = normalizeMetricRoute(pathname);
  const status = c.res.status;
  const suppressed = Boolean(c.get("suppressResponseLog"));

  console.log(
    JSON.stringify({
      ts: new Date().toISOString(),
      method: c.req.method,
      route,
      status,
      duration_ms: durationMs,
      body_logged: false,
      sensitive_response_suppressed: suppressed,
    })
  );

  if (pathname !== "/api/v1/health") {
    const metricPromise = recordApiMetric(c.env.DB, route, status).catch(() => {});
    try {
      c.executionCtx.waitUntil(metricPromise);
    } catch {
      await metricPromise;
    }
  }
});

app.get("/api/v1/health", (c) => {
  return c.json({
    ok: true,
    server_time: new Date().toISOString(),
  });
});

app.route("/api/v1/client", clientRoutes);
app.route("/api/v1/admin", adminRoutes);

app.notFound((c) => {
  applySecurityHeaders(c);
  return c.json({ code: "NOT_FOUND", message: "接口不存在" }, 404);
});

app.onError((err, c) => {
  console.error(
    JSON.stringify({
      ts: new Date().toISOString(),
      level: "error",
      route: new URL(c.req.url).pathname,
      error: err instanceof Error ? err.message : "Unknown error",
    })
  );
  applySecurityHeaders(c);
  return c.json(
    {
      code: "INTERNAL_ERROR",
      message: "服务端内部错误",
    },
    500
  );
});

export default app;
