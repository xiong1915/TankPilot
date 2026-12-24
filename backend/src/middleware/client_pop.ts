import type { MiddlewareHandler } from "hono";
import type { AppVariables, Env } from "../types.js";
import {
  b64urlDecode,
  ed25519Verify,
  importEd25519PublicKey,
  isValidB64urlNoPad,
  sha256Hex,
} from "../crypto.js";

const DEVICE_ID_RE = /^[A-Za-z0-9_-]{8,128}$/;
const NONCE_RE = /^[A-Za-z0-9_-]{16,64}$/;
const MAX_TIMESTAMP_SKEW_SECONDS = 300;
const NONCE_TTL_SECONDS = 600;

export const clientPopMiddleware: MiddlewareHandler<{
  Bindings: Env;
  Variables: AppVariables;
}> = async (c, next) => {
  const deviceId = c.req.header("X-Device-Id")?.trim() ?? "";
  const devicePublicKeyB64 = c.req.header("X-Device-Public-Key")?.trim() ?? "";
  const tsHeader = c.req.header("X-Device-Timestamp")?.trim() ?? "";
  const nonce = c.req.header("X-Device-Nonce")?.trim() ?? "";
  const signatureB64 = c.req.header("X-Device-Signature")?.trim() ?? "";

  if (
    !DEVICE_ID_RE.test(deviceId) ||
    !isValidB64urlNoPad(devicePublicKeyB64, 32) ||
    !/^\d{10,13}$/.test(tsHeader) ||
    !NONCE_RE.test(nonce) ||
    !isValidB64urlNoPad(signatureB64, 64)
  ) {
    return c.json(
      {
        code: "INVALID_POP_HEADERS",
        message: "缺少或格式错误的设备持有证明 (PoP) 请求头",
      },
      401
    );
  }

  const ts = Number(tsHeader);
  const nowSec = Math.floor(Date.now() / 1000);
  if (!Number.isFinite(ts) || Math.abs(nowSec - ts) > MAX_TIMESTAMP_SKEW_SECONDS) {
    return c.json(
      {
        code: "TIMESTAMP_SKEW",
        message: "设备时间戳超出允许误差范围 (±300s)",
      },
      401
    );
  }

  const rawBody = await c.req.text();
  const bodyHashHex = await sha256Hex(rawBody);
  const path = new URL(c.req.url).pathname;
  const canonicalString = `${c.req.method.toUpperCase()}\n${path}\n${tsHeader}\n${nonce}\n${bodyHashHex}`;

  let sigValid = false;
  try {
    const pubKey = await importEd25519PublicKey(devicePublicKeyB64);
    sigValid = await ed25519Verify(pubKey, canonicalString, signatureB64);
  } catch {
    sigValid = false;
  }

  if (!sigValid) {
    return c.json(
      {
        code: "INVALID_DEVICE_SIGNATURE",
        message: "设备 Ed25519 PoP 签名验证失败",
      },
      401
    );
  }

  // Enforce Device-Id / Public-Key binding consistency before recording nonce
  const existingDevices = await c.env.DB.prepare(
    "SELECT id, device_public_key_b64 FROM devices WHERE id = ? OR device_public_key_b64 = ?"
  )
    .bind(deviceId, devicePublicKeyB64)
    .all<{ id: string; device_public_key_b64: string }>();

  for (const row of existingDevices.results) {
    if (row.id !== deviceId || row.device_public_key_b64 !== devicePublicKeyB64) {
      return c.json(
        {
          code: "DEVICE_KEY_CONFLICT",
          message: "设备标识与已注册设备公钥冲突",
        },
        403
      );
    }
  }

  // Prune expired nonces and atomically insert current nonce
  await c.env.DB.prepare("DELETE FROM device_nonces WHERE expires_at < ?")
    .bind(nowSec)
    .run();

  const insertNonce = await c.env.DB.prepare(
    "INSERT OR IGNORE INTO device_nonces (nonce, device_id, expires_at) VALUES (?, ?, ?)"
  )
    .bind(nonce, deviceId, nowSec + NONCE_TTL_SECONDS)
    .run();

  if ((insertNonce.meta.changes ?? 0) !== 1) {
    return c.json(
      {
        code: "NONCE_REPLAYED",
        message: "检测到重放请求 (Nonce 已使用)",
      },
      401
    );
  }

  const rawPubKey = b64urlDecode(devicePublicKeyB64);
  const devicePublicKeySha256 = await sha256Hex(rawPubKey);

  c.set("pop", {
    deviceId,
    devicePublicKeyB64,
    devicePublicKeySha256,
    rawBody,
    timestamp: ts,
    nonce,
  });

  await next();
};
