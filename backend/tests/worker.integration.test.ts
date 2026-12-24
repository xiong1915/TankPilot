import { execFileSync, spawn, type ChildProcess } from "node:child_process";
import fs from "node:fs";
import net from "node:net";
import os from "node:os";
import path from "node:path";
import { afterAll, beforeAll, describe, expect, it } from "vitest";
import {
  b64urlEncode,
  canonicalJson,
  ed25519Sign,
  ed25519Verify,
  generateTotpCode,
  importEd25519PrivateKey,
  importEd25519PublicKey,
  sha256Hex,
} from "../src/crypto.js";
import { generateSeedAdminSql } from "../src/cli/seed_admin.js";
import app from "../src/index.js";
import type { Env } from "../src/types.js";

const BACKEND_DIR = path.resolve(process.cwd());
const DEV_KEYS_DIR = path.resolve(BACKEND_DIR, "..", ".dev_keys");

interface DevKeyBundle {
  license: { private_pkcs8_b64u: string; public_raw_b64u: string };
  update: { private_pkcs8_b64u: string; public_raw_b64u: string };
  terms: { private_pkcs8_b64u: string; public_raw_b64u: string };
  activation_code_hmac_key: string;
  admin_data_key: string;
}

interface DeviceIdentity {
  deviceId: string;
  privateKey: CryptoKey;
  publicKeyB64: string;
  publicKeySha256: string;
  fingerprintHash: string;
}

async function createDeviceIdentity(fingerprintSeed: string): Promise<DeviceIdentity> {
  const kp = (await crypto.subtle.generateKey(
    { name: "Ed25519" },
    true,
    ["sign", "verify"]
  )) as CryptoKeyPair;
  const rawPub = new Uint8Array((await crypto.subtle.exportKey("raw", kp.publicKey)) as ArrayBuffer);
  return {
    deviceId: crypto.randomUUID(),
    privateKey: kp.privateKey,
    publicKeyB64: b64urlEncode(rawPub),
    publicKeySha256: await sha256Hex(rawPub),
    fingerprintHash: await sha256Hex(`TankPilot:v1:${fingerprintSeed}`),
  };
}

async function buildPopHeaders(
  device: DeviceIdentity,
  method: string,
  pathname: string,
  rawBody: string,
  overrides?: Partial<{
    deviceId: string;
    publicKeyB64: string;
    timestamp: string;
    nonce: string;
    signature: string;
  }>
): Promise<Record<string, string>> {
  const ts = overrides?.timestamp ?? String(Math.floor(Date.now() / 1000));
  const nonce =
    overrides?.nonce ??
    Array.from(crypto.getRandomValues(new Uint8Array(16)))
      .map((b) => b.toString(16).padStart(2, "0"))
      .join("");
  const bodyHash = await sha256Hex(rawBody);
  const canonical = `${method.toUpperCase()}\n${pathname}\n${ts}\n${nonce}\n${bodyHash}`;
  const sig = overrides?.signature ?? (await ed25519Sign(device.privateKey, canonical));

  return {
    "Content-Type": "application/json",
    "X-Device-Id": overrides?.deviceId ?? device.deviceId,
    "X-Device-Public-Key": overrides?.publicKeyB64 ?? device.publicKeyB64,
    "X-Device-Timestamp": ts,
    "X-Device-Nonce": nonce,
    "X-Device-Signature": sig,
  };
}

function getFreePort(): Promise<number> {
  return new Promise((resolve, reject) => {
    const srv = net.createServer();
    srv.unref();
    srv.on("error", reject);
    srv.listen(0, "127.0.0.1", () => {
      const addr = srv.address();
      if (addr && typeof addr === "object") {
        const port = addr.port;
        srv.close(() => resolve(port));
      } else {
        srv.close(() => reject(new Error("Failed to acquire port")));
      }
    });
  });
}

function extractCookie(res: Response, name: string): string | null {
  const raw = res.headers.get("set-cookie");
  if (!raw) return null;
  const match = raw.match(new RegExp(`${name}=([^;]+)`));
  return match ? match[0] : null;
}

describe("TankPilot Worker + local D1 HTTP integration", () => {
  let baseUrl = "";
  let persistDir = "";
  let tempSqlFile = "";
  let createdDevVars = false;
  let workerProc: ChildProcess | null = null;
  let devKeys: DevKeyBundle;

  const ADMIN_USER = "testadmin";
  const ADMIN_PASS = crypto.randomUUID();
  const ADMIN_TOTP_SECRET = Array.from(crypto.getRandomValues(new Uint8Array(32)), n => "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567"[n & 31]).join("");

  const SETUP_ADMIN_USER = "setupadmin";
  const SETUP_ADMIN_PASS = crypto.randomUUID();

  beforeAll(async () => {
    const bundlePath = path.join(DEV_KEYS_DIR, "dev_keys.json");
    devKeys = JSON.parse(fs.readFileSync(bundlePath, "utf8")) as DevKeyBundle;

    const devVarsPath = path.join(BACKEND_DIR, ".dev.vars");
    if (!fs.existsSync(devVarsPath)) {
      const srcVars = fs.readFileSync(path.join(DEV_KEYS_DIR, "worker.dev.vars"), "utf8");
      fs.writeFileSync(devVarsPath, srcVars, "utf8");
      createdDevVars = true;
    }

    persistDir = fs.mkdtempSync(path.join(os.tmpdir(), "tp-wrangler-d1-"));
    tempSqlFile = path.join(persistDir, "seed.sql");

    // Apply D1 migrations locally into isolated persistDir
    execFileSync(
      "npx.cmd",
      ["wrangler", "d1", "migrations", "apply", "tankpilot-db", "--local", "--persist-to", persistDir],
      { cwd: BACKEND_DIR, windowsHide: true, stdio: "pipe", shell: true }
    );

    // Seed admins using seed_admin.ts generator (deterministic TOTP secret + no-TOTP setup user)
    const admin1 = await generateSeedAdminSql({
      username: ADMIN_USER,
      password: ADMIN_PASS,
      adminDataKey: devKeys.admin_data_key,
      totpSecretB32: ADMIN_TOTP_SECRET,
      iterations: 100_000,
    });
    const admin2 = await generateSeedAdminSql({
      username: SETUP_ADMIN_USER,
      password: SETUP_ADMIN_PASS,
      adminDataKey: devKeys.admin_data_key,
      totpSecretB32: null,
      iterations: 400_000,
    });
    fs.writeFileSync(tempSqlFile, admin1.sql + "\n" + admin2.sql, "utf8");

    execFileSync(
      "npx.cmd",
      [
        "wrangler",
        "d1",
        "execute",
        "tankpilot-db",
        "--local",
        "--persist-to",
        persistDir,
        "--file",
        tempSqlFile,
      ],
      { cwd: BACKEND_DIR, windowsHide: true, stdio: "pipe", shell: true }
    );

    const port = await getFreePort();
    baseUrl = `http://127.0.0.1:${port}`;

    workerProc = spawn(
      "npx.cmd",
      [
        "wrangler",
        "dev",
        "--local",
        "--ip",
        "127.0.0.1",
        "--port",
        String(port),
        "--inspector-port",
        "0",
        "--persist-to",
        persistDir,
      ],
      {
        cwd: BACKEND_DIR,
        windowsHide: true,
        shell: true,
        stdio: ["ignore", "pipe", "pipe"],
      }
    );

    let logs = "";
    workerProc.stdout?.on("data", (d: Buffer) => {
      logs += d.toString("utf8");
    });
    workerProc.stderr?.on("data", (d: Buffer) => {
      logs += d.toString("utf8");
    });

    const deadline = Date.now() + 25_000;
    let ready = false;
    while (Date.now() < deadline) {
      try {
        const res = await fetch(`${baseUrl}/api/v1/health`);
        if (res.ok) {
          ready = true;
          break;
        }
      } catch {
        // Retry until ready
      }
      await new Promise((r) => setTimeout(r, 250));
    }
    if (!ready) {
      throw new Error(`wrangler dev --local failed to start within 25s. Logs:\n${logs}`);
    }
  }, 45_000);

  afterAll(async () => {
    if (workerProc && workerProc.pid) {
      try {
        execFileSync("taskkill", ["/PID", String(workerProc.pid), "/T", "/F"], {
          windowsHide: true,
          stdio: "ignore",
        });
      } catch {
        workerProc.kill("SIGKILL");
      }
      await new Promise((r) => setTimeout(r, 300));
    }
    if (createdDevVars) {
      const devVarsPath = path.join(BACKEND_DIR, ".dev.vars");
      if (fs.existsSync(devVarsPath)) {
        fs.rmSync(devVarsPath, { force: true });
      }
    }
    if (persistDir && fs.existsSync(persistDir)) {
      fs.rmSync(persistDir, { recursive: true, force: true });
    }
  });

  async function adminLogin(
    username = ADMIN_USER,
    password = ADMIN_PASS,
    totpSecret: string | null = ADMIN_TOTP_SECRET
  ): Promise<{ cookie: string; csrfToken: string }> {
    const totp_code = totpSecret ? await generateTotpCode(totpSecret) : undefined;
    const res = await fetch(`${baseUrl}/api/v1/admin/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username, password, totp_code }),
    });
    expect(res.status).toBe(200);
    const cookie = extractCookie(res, "tp_admin_session");
    expect(cookie).toBeTruthy();
    const data = (await res.json()) as { csrf_token: string };
    return { cookie: cookie!, csrfToken: data.csrf_token };
  }

  it("serves /health with security headers and returns 404 before terms are published", async () => {
    const res = await fetch(`${baseUrl}/api/v1/health`);
    expect(res.status).toBe(200);
    expect(res.headers.get("X-Content-Type-Options")).toBe("nosniff");
    expect(res.headers.get("X-Frame-Options")).toBe("DENY");
    expect(res.headers.get("Referrer-Policy")).toBe("no-referrer");
    expect(res.headers.get("Cache-Control")).toBe("no-store");
    expect(res.headers.get("Content-Security-Policy")).toBe("default-src 'self'");
    const body = (await res.json()) as { ok: boolean; server_time: string };
    expect(body.ok).toBe(true);
    expect(Number.isFinite(Date.parse(body.server_time))).toBe(true);

    const termsRes = await fetch(`${baseUrl}/api/v1/client/terms/latest`);
    expect(termsRes.status).toBe(404);
    const termsJson = (await termsRes.json()) as { code: string };
    expect(termsJson.code).toBe("NO_PUBLISHED_TERMS");
  });

  it("enforces admin 401 unauth, TOTP requirement/validation, TOTP setup gating, and CSRF", async () => {
    // Unauthenticated
    const unauth = await fetch(`${baseUrl}/api/v1/admin/overview`);
    expect(unauth.status).toBe(401);

    // TOTP missing for TOTP-enabled admin
    const noTotp = await fetch(`${baseUrl}/api/v1/admin/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: ADMIN_USER, password: ADMIN_PASS }),
    });
    expect(noTotp.status).toBe(403);
    expect(((await noTotp.json()) as { code: string }).code).toBe("TOTP_REQUIRED");

    // Wrong TOTP
    const wrongTotp = await fetch(`${baseUrl}/api/v1/admin/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        username: ADMIN_USER,
        password: ADMIN_PASS,
        totp_code: "000000",
      }),
    });
    // Note: minuscule 1e-6 chance 000000 is valid; handle cleanly
    if (wrongTotp.status !== 200) {
      expect(wrongTotp.status).toBe(401);
      expect(((await wrongTotp.json()) as { code: string }).code).toBe("INVALID_TOTP");
    }

    // Valid login (also verifies 400k PBKDF2-SHA256 in workerd via setupadmin)
    const setupSession = await adminLogin(SETUP_ADMIN_USER, SETUP_ADMIN_PASS, null);

    // REQUIRE_ADMIN_TOTP=1 blocks business routes until TOTP enabled
    const blockedOverview = await fetch(`${baseUrl}/api/v1/admin/overview`, {
      headers: { Cookie: setupSession.cookie },
    });
    expect(blockedOverview.status).toBe(403);
    expect(((await blockedOverview.json()) as { code: string }).code).toBe(
      "TOTP_SETUP_REQUIRED"
    );

    // Missing CSRF on mutating route -> 403 CSRF_INVALID
    const missingCsrf = await fetch(`${baseUrl}/api/v1/admin/auth/totp/setup`, {
      method: "POST",
      headers: { Cookie: setupSession.cookie },
    });
    expect(missingCsrf.status).toBe(403);
    expect(((await missingCsrf.json()) as { code: string }).code).toBe("CSRF_INVALID");

    // Setup + Enable TOTP unlocks overview
    const setupRes = await fetch(`${baseUrl}/api/v1/admin/auth/totp/setup`, {
      method: "POST",
      headers: {
        Cookie: setupSession.cookie,
        "X-CSRF-Token": setupSession.csrfToken,
      },
    });
    expect(setupRes.status).toBe(200);
    const { secret_b32 } = (await setupRes.json()) as { secret_b32: string };
    const code = await generateTotpCode(secret_b32);

    const enableRes = await fetch(`${baseUrl}/api/v1/admin/auth/totp/enable`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Cookie: setupSession.cookie,
        "X-CSRF-Token": setupSession.csrfToken,
      },
      body: JSON.stringify({ totp_code: code }),
    });
    expect(enableRes.status).toBe(200);

    const unlockedOverview = await fetch(`${baseUrl}/api/v1/admin/overview`, {
      headers: { Cookie: setupSession.cookie },
    });
    expect(unlockedOverview.status).toBe(200);
  });

  it("handles concurrent duplicate activation (409), PoP security, idempotent/reinstall recovery, and lifecycle controls", async () => {
    const { cookie, csrfToken } = await adminLogin();

    // Generate 2 month licenses
    const genRes = await fetch(`${baseUrl}/api/v1/admin/licenses/generate`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Cookie: cookie,
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify({
        name: "Integration Batch",
        note: "Test batch",
        license_type: "month",
        quantity: 2,
      }),
    });
    expect(genRes.status).toBe(201);
    const genData = (await genRes.json()) as {
      codes: string[];
      licenses: Array<{ id: string; code_masked: string }>;
    };
    expect(genData.codes).toHaveLength(2);
    const [code1, code2] = genData.codes as [string, string];
    const lic1Id = genData.licenses[0]!.id;

    // Verify masked listing, CSV export, and audit logs NEVER expose plaintext codes
    const listRes = await fetch(`${baseUrl}/api/v1/admin/licenses`, {
      headers: { Cookie: cookie },
    });
    const listText = await listRes.text();
    expect(listText).not.toContain(code1);
    expect(listText).not.toContain(code2);

    const exportRes = await fetch(`${baseUrl}/api/v1/admin/licenses/export`, {
      headers: { Cookie: cookie },
    });
    expect(exportRes.status).toBe(200);
    expect(exportRes.headers.get("Content-Type")).toContain("text/csv");
    const csvText = await exportRes.text();
    expect(csvText).not.toContain(code1);
    expect(csvText).toContain("***-*****");

    const auditRes = await fetch(`${baseUrl}/api/v1/admin/audit-logs`, {
      headers: { Cookie: cookie },
    });
    const auditText = await auditRes.text();
    expect(auditText).not.toContain(code1);

    // Concurrent duplicate activation race on code1 from 3 distinct devices
    const devA = await createDeviceIdentity("machine-alpha");
    const devB = await createDeviceIdentity("machine-beta");
    const racers = [
      devA,
      devB,
      await createDeviceIdentity("machine-gamma"),
    ];
    const racerRequests = await Promise.all(
      racers.map(async (d, idx) => {
        const body = JSON.stringify({
          activation_code: code1,
          device_fingerprint_hash: d.fingerprintHash,
          device_label: `Win11-Racer-${idx}`,
          app_version: "0.1.0-alpha.1",
        });
        const headers = await buildPopHeaders(d, "POST", "/api/v1/client/activate", body);
        return { dev: d, body, headers };
      })
    );

    const raceResponses = await Promise.all(
      racerRequests.map((req) =>
        fetch(`${baseUrl}/api/v1/client/activate`, {
          method: "POST",
          headers: req.headers,
          body: req.body,
        })
      )
    );

    const raceStatuses = raceResponses.map((r) => r.status);
    const winners = raceResponses.filter((r) => r.status === 200);
    expect(winners).toHaveLength(1);
    const loserResponses = raceResponses.filter((r) => r.status !== 200);
    expect(loserResponses).toHaveLength(racers.length - 1);
    for (const loser of loserResponses) {
      expect([403, 409]).toContain(loser.status);
      const errBody = (await loser.json()) as { code: string };
      expect(["LICENSE_ALREADY_BOUND", "DEVICE_MISMATCH"]).toContain(errBody.code);
    }

    const winnerIdx = raceResponses.findIndex((r) => r.status === 200);
    const winnerDev = racers[winnerIdx]!;
    const loserDev = racers[(winnerIdx + 1) % racers.length]!;
    const winnerBody = (await raceResponses[winnerIdx]!.json()) as {
      credential: { payload: Record<string, unknown>; signature_b64: string };
    };

    // Verify client-side Ed25519 credential signature using dev public key
    const licPubKey = await importEd25519PublicKey(devKeys.license.public_raw_b64u);
    const credValid = await ed25519Verify(
      licPubKey,
      canonicalJson(winnerBody.credential.payload),
      winnerBody.credential.signature_b64
    );
    expect(credValid).toBe(true);
    expect(winnerBody.credential.payload["license_id"]).toBe(lic1Id);
    expect(winnerBody.credential.payload["device_public_key_sha256"]).toBe(
      winnerDev.publicKeySha256
    );

    // Same-device idempotent recover
    const idempBody = JSON.stringify({
      activation_code: code1,
      device_fingerprint_hash: winnerDev.fingerprintHash,
      device_label: "Win11-Winner",
      app_version: "0.1.0-alpha.1",
    });
    const idempRes = await fetch(`${baseUrl}/api/v1/client/activate`, {
      method: "POST",
      headers: await buildPopHeaders(winnerDev, "POST", "/api/v1/client/activate", idempBody),
      body: idempBody,
    });
    expect(idempRes.status).toBe(200);
    const idempData = (await idempRes.json()) as {
      credential: { payload: { expires_at: string } };
    };
    expect(idempData.credential.payload.expires_at).toBe(
      winnerBody.credential.payload["expires_at"]
    );

    // Cross-device rejection (different device_id + different fingerprint)
    const crossBody = JSON.stringify({
      activation_code: code1,
      device_fingerprint_hash: loserDev.fingerprintHash,
      device_label: "Win11-Loser",
      app_version: "0.1.0-alpha.1",
    });
    const crossRes = await fetch(`${baseUrl}/api/v1/client/activate`, {
      method: "POST",
      headers: await buildPopHeaders(loserDev, "POST", "/api/v1/client/activate", crossBody),
      body: crossBody,
    });
    expect(crossRes.status).toBe(403);
    expect(((await crossRes.json()) as { code: string }).code).toBe("DEVICE_MISMATCH");

    // Same-machine reinstall recovery (different device_id, SAME fingerprint_hash): 2 allowed, 3rd -> 403
    let activeDev = winnerDev;
    for (let attempt = 1; attempt <= 3; attempt++) {
      const freshKeyDev = await createDeviceIdentity("unused");
      // Same physical machine fingerprint as winnerDev
      freshKeyDev.fingerprintHash = winnerDev.fingerprintHash;
      const reinstallBody = JSON.stringify({
        activation_code: code1,
        device_fingerprint_hash: freshKeyDev.fingerprintHash,
        device_label: `Reinstall-${attempt}`,
        app_version: "0.1.0-alpha.1",
      });
      const rRes = await fetch(`${baseUrl}/api/v1/client/activate`, {
        method: "POST",
        headers: await buildPopHeaders(
          freshKeyDev,
          "POST",
          "/api/v1/client/activate",
          reinstallBody
        ),
        body: reinstallBody,
      });
      if (attempt <= 2) {
        expect(rRes.status).toBe(200);
        activeDev = freshKeyDev;
      } else {
        expect(rRes.status).toBe(403);
        expect(((await rRes.json()) as { code: string }).code).toBe(
          "REINSTALL_RECOVERY_CAP_EXCEEDED"
        );
      }
    }

    // PoP Nonce replay check -> 401 NONCE_REPLAYED
    const hbBody = JSON.stringify({ license_id: lic1Id, app_version: "0.1.0-alpha.1" });
    const popHeaders = await buildPopHeaders(activeDev, "POST", "/api/v1/client/heartbeat", hbBody);
    const hb1 = await fetch(`${baseUrl}/api/v1/client/heartbeat`, {
      method: "POST",
      headers: popHeaders,
      body: hbBody,
    });
    expect(hb1.status).toBe(200);

    const hbReplay = await fetch(`${baseUrl}/api/v1/client/heartbeat`, {
      method: "POST",
      headers: popHeaders, // Exact same nonce & signature
      body: hbBody,
    });
    expect(hbReplay.status).toBe(401);
    expect(((await hbReplay.json()) as { code: string }).code).toBe("NONCE_REPLAYED");

    // Device-Id / Public-Key conflict -> 403 DEVICE_KEY_CONFLICT
    const rogueKeyDev = await createDeviceIdentity("rogue");
    const conflictHeaders = await buildPopHeaders(
      rogueKeyDev,
      "POST",
      "/api/v1/client/heartbeat",
      hbBody,
      { deviceId: activeDev.deviceId }
    );
    const conflictRes = await fetch(`${baseUrl}/api/v1/client/heartbeat`, {
      method: "POST",
      headers: conflictHeaders,
      body: hbBody,
    });
    expect(conflictRes.status).toBe(403);
    expect(((await conflictRes.json()) as { code: string }).code).toBe("DEVICE_KEY_CONFLICT");

    // Disable -> heartbeat 403 LICENSE_DISABLED; Enable -> heartbeat 200
    const disRes = await fetch(`${baseUrl}/api/v1/admin/licenses/${lic1Id}/disable`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Cookie: cookie,
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify({ reason: "audit hold" }),
    });
    expect(disRes.status).toBe(200);

    const hbDisabled = await fetch(`${baseUrl}/api/v1/client/heartbeat`, {
      method: "POST",
      headers: await buildPopHeaders(activeDev, "POST", "/api/v1/client/heartbeat", hbBody),
      body: hbBody,
    });
    expect(hbDisabled.status).toBe(403);
    expect(((await hbDisabled.json()) as { code: string }).code).toBe("LICENSE_DISABLED");

    const enRes = await fetch(`${baseUrl}/api/v1/admin/licenses/${lic1Id}/enable`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Cookie: cookie,
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify({ reason: "cleared" }),
    });
    expect(enRes.status).toBe(200);

    const hbReenabled = await fetch(`${baseUrl}/api/v1/client/heartbeat`, {
      method: "POST",
      headers: await buildPopHeaders(activeDev, "POST", "/api/v1/client/heartbeat", hbBody),
      body: hbBody,
    });
    expect(hbReenabled.status).toBe(200);

    // Controlled Rebind -> old device heartbeat 403 DEVICE_REBOUND, new device claims slot
    const rebindRes = await fetch(`${baseUrl}/api/v1/admin/licenses/${lic1Id}/rebind`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Cookie: cookie,
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify({ reason: "user replaced PC" }),
    });
    expect(rebindRes.status).toBe(200);

    const hbAfterRebind = await fetch(`${baseUrl}/api/v1/client/heartbeat`, {
      method: "POST",
      headers: await buildPopHeaders(activeDev, "POST", "/api/v1/client/heartbeat", hbBody),
      body: hbBody,
    });
    expect(hbAfterRebind.status).toBe(403);
    expect(((await hbAfterRebind.json()) as { code: string }).code).toBe("DEVICE_REBOUND");

    const newMachineDev = await createDeviceIdentity("brand-new-pc");
    const claimRebindBody = JSON.stringify({
      activation_code: code1,
      device_fingerprint_hash: newMachineDev.fingerprintHash,
      device_label: "New-PC",
      app_version: "0.1.0-alpha.1",
    });
    const claimRebindRes = await fetch(`${baseUrl}/api/v1/client/activate`, {
      method: "POST",
      headers: await buildPopHeaders(
        newMachineDev,
        "POST",
        "/api/v1/client/activate",
        claimRebindBody
      ),
      body: claimRebindBody,
    });
    expect(claimRebindRes.status).toBe(200);

    // Revoke -> heartbeat 403 LICENSE_REVOKED
    const revRes = await fetch(`${baseUrl}/api/v1/admin/licenses/${lic1Id}/revoke`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Cookie: cookie,
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify({ reason: "chargeback" }),
    });
    expect(revRes.status).toBe(200);

    const hbRevoked = await fetch(`${baseUrl}/api/v1/client/heartbeat`, {
      method: "POST",
      headers: await buildPopHeaders(newMachineDev, "POST", "/api/v1/client/heartbeat", hbBody),
      body: hbBody,
    });
    expect(hbRevoked.status).toBe(403);
    expect(((await hbRevoked.json()) as { code: string }).code).toBe("LICENSE_REVOKED");
  });

  it("publishes immutable update manifests and signs/archives terms", async () => {
    const { cookie, csrfToken } = await adminLogin();

    // Create & publish offline-signed release
    const payload = {
      schema_version: 1,
      channel: "stable",
      version: "0.1.0-alpha.1",
      version_code: 100,
      min_supported_version_code: 100,
      download_url: "https://downloads.tankpilot.example/TankPilot-0.1.0-alpha.1-portable-win64.zip",
      sha256: "a".repeat(64),
      size_bytes: 1234567,
      changelog_md: "- Initial alpha release",
      published_at: "2026-12-24T10:00:00Z",
    };
    const manifestPayloadJson = canonicalJson(payload);
    const updatePrivKey = await importEd25519PrivateKey(devKeys.update.private_pkcs8_b64u);
    const manifestSig = await ed25519Sign(updatePrivKey, manifestPayloadJson);

    const createRelRes = await fetch(`${baseUrl}/api/v1/admin/releases`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Cookie: cookie,
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify({
        version: payload.version,
        version_code: payload.version_code,
        channel: payload.channel,
        download_url: payload.download_url,
        sha256: payload.sha256,
        size_bytes: payload.size_bytes,
        min_supported_version_code: payload.min_supported_version_code,
        changelog_md: payload.changelog_md,
        manifest_payload_json: manifestPayloadJson,
        manifest_signature_b64: manifestSig,
      }),
    });
    expect(createRelRes.status).toBe(201);
    const { release } = (await createRelRes.json()) as { release: { id: string } };

    // Before publish -> client updates endpoint returns 404
    const prePubRes = await fetch(`${baseUrl}/api/v1/client/updates/manifest?channel=stable`);
    expect(prePubRes.status).toBe(404);

    // Publish
    const pubRelRes = await fetch(`${baseUrl}/api/v1/admin/releases/${release.id}/publish`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Cookie: cookie,
        "X-CSRF-Token": csrfToken,
      },
      body: "{}",
    });
    expect(pubRelRes.status).toBe(200);

    const manifestRes = await fetch(`${baseUrl}/api/v1/client/updates/manifest?channel=stable`);
    expect(manifestRes.status).toBe(200);
    const manifestData = (await manifestRes.json()) as {
      payload: typeof payload;
      signature_b64: string;
    };
    expect(manifestData.signature_b64).toBe(manifestSig);
    expect(manifestData.payload.published_at).toBe(payload.published_at); // Immutable!

    const updatePubKey = await importEd25519PublicKey(devKeys.update.public_raw_b64u);
    expect(
      await ed25519Verify(
        updatePubKey,
        canonicalJson(manifestData.payload),
        manifestData.signature_b64
      )
    ).toBe(true);

    // Create & publish Terms v1 then v2 (v1 archived)
    const t1Res = await fetch(`${baseUrl}/api/v1/admin/terms`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Cookie: cookie,
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify({
        version: "1.0.0",
        version_code: 1,
        title: "《TankPilot 用户服务协议》v1",
        content_text: "第一版协议正文内容",
        effective_at: "2026-12-24T00:00:00Z",
      }),
    });
    expect(t1Res.status).toBe(201);
    const t1 = (await t1Res.json()) as { terms: { id: string } };

    const pubT1 = await fetch(`${baseUrl}/api/v1/admin/terms/${t1.terms.id}/publish`, {
      method: "POST",
      headers: { Cookie: cookie, "X-CSRF-Token": csrfToken },
    });
    expect(pubT1.status).toBe(200);

    const t2Res = await fetch(`${baseUrl}/api/v1/admin/terms`, {
      method: "POST",
      headers: {
        "Content-Type": "application/json",
        Cookie: cookie,
        "X-CSRF-Token": csrfToken,
      },
      body: JSON.stringify({
        version: "1.1.0",
        version_code: 2,
        title: "《TankPilot 用户服务协议》v1.1",
        content_text: "第二版更新协议正文内容",
        effective_at: "2026-12-24T00:00:00Z",
      }),
    });
    expect(t2Res.status).toBe(201);
    const t2 = (await t2Res.json()) as { terms: { id: string } };

    const pubT2 = await fetch(`${baseUrl}/api/v1/admin/terms/${t2.terms.id}/publish`, {
      method: "POST",
      headers: { Cookie: cookie, "X-CSRF-Token": csrfToken },
    });
    expect(pubT2.status).toBe(200);

    const latestTermsRes = await fetch(`${baseUrl}/api/v1/client/terms/latest`);
    expect(latestTermsRes.status).toBe(200);
    const latestTermsData = (await latestTermsRes.json()) as {
      terms_manifest: { payload: { version: string; version_code: number }; signature_b64: string };
    };
    expect(latestTermsData.terms_manifest.payload.version).toBe("1.1.0");
    expect(latestTermsData.terms_manifest.payload.version_code).toBe(2);

    const termsPubKey = await importEd25519PublicKey(devKeys.terms.public_raw_b64u);
    expect(
      await ed25519Verify(
        termsPubKey,
        canonicalJson(latestTermsData.terms_manifest.payload),
        latestTermsData.terms_manifest.signature_b64
      )
    ).toBe(true);

    // Check v1 was archived
    const archivedListRes = await fetch(`${baseUrl}/api/v1/admin/terms?status=archived`, {
      headers: { Cookie: cookie },
    });
    const archivedList = (await archivedListRes.json()) as {
      items: Array<{ version: string; status: string }>;
    };
    expect(archivedList.items.some((x) => x.version === "1.0.0" && x.status === "archived")).toBe(
      true
    );

    // Metrics endpoint recorded traffic
    const metricsRes = await fetch(`${baseUrl}/api/v1/admin/metrics?hours=24`, {
      headers: { Cookie: cookie },
    });
    expect(metricsRes.status).toBe(200);
    const metricsData = (await metricsRes.json()) as { summary: { total_requests: number } };
    expect(metricsData.summary.total_requests).toBeGreaterThan(0);
  });

  it("rate limits admin login attempts (429 after 5 requests / 5m)", async () => {
    const targetUser = "ratelimit_probe_user";
    for (let i = 1; i <= 5; i++) {
      const r = await fetch(`${baseUrl}/api/v1/admin/auth/login`, {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ username: targetUser, password: "wrong-password" }),
      });
      expect(r.status).toBe(401);
    }

    const r6 = await fetch(`${baseUrl}/api/v1/admin/auth/login`, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ username: targetUser, password: "wrong-password" }),
    });
    expect(r6.status).toBe(429);
    expect(r6.headers.get("Retry-After")).toBeTruthy();
    expect(((await r6.json()) as { code: string }).code).toBe("RATE_LIMITED");
  });

  it("deterministically returns 409 LICENSE_ALREADY_BOUND when atomic UPDATE loses race (meta.changes === 0)", async () => {
    const dev1 = await createDeviceIdentity("race-1");
    const dev2 = await createDeviceIdentity("race-2");
    const { generateActivationCode, hmacSha256Hex } = await import("../src/crypto.js");
    const { code, codePrefix } = await generateActivationCode();
    const codeHmac = await hmacSha256Hex(devKeys.activation_code_hmac_key, code);

    const licId = crypto.randomUUID();
    let selectCount = 0;

    // Minimal stateful mock D1 simulating two concurrent callers both observing status='unused'
    // before the first UPDATE flips it and the second UPDATE yields meta.changes=0
    let claimedBy: string | null = null;
    const mockDb = {
      prepare(sql: string) {
        return {
          bind(...args: unknown[]) {
            return {
              async first<T>() {
                if (sql.includes("FROM licenses WHERE code_hmac")) {
                  selectCount++;
                  return {
                    id: licId,
                    batch_id: null,
                    code_hmac: codeHmac,
                    code_prefix: codePrefix,
                    license_type: "month",
                    duration_days: 30,
                    status: "unused", // Both concurrent readers see unused
                    bound_device_id: null,
                    activated_at: null,
                    expires_at: null,
                    license_version: 1,
                    rebind_count: 0,
                    created_at: new Date().toISOString(),
                    updated_at: new Date().toISOString(),
                  } as T;
                }
                if (sql.includes("FROM licenses WHERE id = ?")) {
                  return {
                    id: licId,
                    batch_id: null,
                    code_hmac: codeHmac,
                    code_prefix: codePrefix,
                    license_type: "month",
                    duration_days: 30,
                    status: "active",
                    bound_device_id: claimedBy,
                    activated_at: new Date().toISOString(),
                    expires_at: new Date(Date.now() + 30 * 86400_000).toISOString(),
                    license_version: 1,
                    rebind_count: 0,
                    created_at: new Date().toISOString(),
                    updated_at: new Date().toISOString(),
                  } as T;
                }
                if (sql.includes("INSERT INTO rate_limit_buckets")) {
                  return { count: 1, reset_at: Math.floor(Date.now() / 1000) + 60 } as T;
                }
                return null;
              },
              async all<T>() {
                return { results: [] as T[], success: true, meta: {} };
              },
              async run() {
                if (sql.includes("UPDATE licenses") && sql.includes("status = 'unused'")) {
                  if (claimedBy === null) {
                    claimedBy = String(args[0]);
                    return { success: true, meta: { changes: 1 } };
                  }
                  return { success: true, meta: { changes: 0 } };
                }
                return { success: true, meta: { changes: 1 } };
              },
            };
          },
        };
      },
    } as unknown as D1Database;

    const env: Env = {
      DB: mockDb,
      ENVIRONMENT: "dev",
      LICENSE_SIGNING_PRIVATE_KEY_PKCS8_B64: devKeys.license.private_pkcs8_b64u,
      TERMS_SIGNING_PRIVATE_KEY_PKCS8_B64: devKeys.terms.private_pkcs8_b64u,
      ACTIVATION_CODE_HMAC_KEY: devKeys.activation_code_hmac_key,
      ADMIN_DATA_KEY: devKeys.admin_data_key,
    };

    const body1 = JSON.stringify({
      activation_code: code,
      device_fingerprint_hash: dev1.fingerprintHash,
      device_label: "R1",
      app_version: "0.1.0",
    });
    const body2 = JSON.stringify({
      activation_code: code,
      device_fingerprint_hash: dev2.fingerprintHash,
      device_label: "R2",
      app_version: "0.1.0",
    });

    const req1 = new Request("http://127.0.0.1/api/v1/client/activate", {
      method: "POST",
      headers: await buildPopHeaders(dev1, "POST", "/api/v1/client/activate", body1),
      body: body1,
    });
    const req2 = new Request("http://127.0.0.1/api/v1/client/activate", {
      method: "POST",
      headers: await buildPopHeaders(dev2, "POST", "/api/v1/client/activate", body2),
      body: body2,
    });

    const res1 = await app.fetch(req1, env);
    const res2 = await app.fetch(req2, env);
    expect(selectCount).toBe(2);
    expect(res1.status).toBe(200);
    expect(res2.status).toBe(409);
    expect(((await res2.json()) as { code: string }).code).toBe("LICENSE_ALREADY_BOUND");
  });
});
