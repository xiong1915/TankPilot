import type { SignedLicenseCredential, SignedTermsManifest } from "./types.js";

const B64URL_NOPAD_RE = /^[A-Za-z0-9_-]*$/;
const CROCKFORD_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ";
const RFC4648_B32_ALPHABET = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";

const textEncoder = new TextEncoder();
const textDecoder = new TextDecoder();

export function b64urlEncode(bytes: Uint8Array): string {
  let binary = "";
  const chunkSize = 0x8000;
  for (let i = 0; i < bytes.length; i += chunkSize) {
    const chunk = bytes.subarray(i, i + chunkSize);
    binary += String.fromCharCode(...chunk);
  }
  return btoa(binary).replace(/\+/g, "-").replace(/\//g, "_").replace(/=+$/g, "");
}

export function b64urlDecode(text: string): Uint8Array {
  if (!B64URL_NOPAD_RE.test(text)) {
    throw new Error("Invalid Base64url string (padding or illegal characters present)");
  }
  const mod = text.length % 4;
  if (mod === 1) {
    throw new Error("Invalid Base64url length");
  }
  const padLen = mod === 0 ? 0 : 4 - mod;
  const b64 = text.replace(/-/g, "+").replace(/_/g, "/") + "=".repeat(padLen);
  const binary = atob(b64);
  const out = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i++) {
    out[i] = binary.charCodeAt(i);
  }
  return out;
}

export function isValidB64urlNoPad(text: string, expectedBytes?: number): boolean {
  if (!text || !B64URL_NOPAD_RE.test(text)) {
    return false;
  }
  try {
    const decoded = b64urlDecode(text);
    if (expectedBytes !== undefined && decoded.length !== expectedBytes) {
      return false;
    }
    return true;
  } catch {
    return false;
  }
}

export function bytesToHex(bytes: Uint8Array): string {
  let out = "";
  for (let i = 0; i < bytes.length; i++) {
    out += bytes[i]!.toString(16).padStart(2, "0");
  }
  return out;
}

export function timingSafeEqual(a: Uint8Array, b: Uint8Array): boolean {
  const maxLen = Math.max(a.length, b.length);
  let diff = a.length ^ b.length;
  for (let i = 0; i < maxLen; i++) {
    const va = i < a.length ? a[i]! : 0;
    const vb = i < b.length ? b[i]! : 0;
    diff |= va ^ vb;
  }
  return diff === 0;
}

export function timingSafeEqualStr(a: string, b: string): boolean {
  return timingSafeEqual(textEncoder.encode(a), textEncoder.encode(b));
}

function sortJsonValue(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map((item) => (item === undefined ? null : sortJsonValue(item)));
  }
  if (value !== null && typeof value === "object") {
    const obj = value as Record<string, unknown>;
    const sortedKeys = Object.keys(obj).sort((a, b) => (a < b ? -1 : a > b ? 1 : 0));
    const result: Record<string, unknown> = {};
    for (const k of sortedKeys) {
      const v = obj[k];
      if (v !== undefined) {
        result[k] = sortJsonValue(v);
      }
    }
    return result;
  }
  return value;
}

/**
 * Produces canonical UTF-8 JSON matching Python:
 * `json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False)`
 */
export function canonicalJson(value: unknown): string {
  return JSON.stringify(sortJsonValue(value));
}

export async function sha256Bytes(data: Uint8Array | string): Promise<Uint8Array> {
  const input = typeof data === "string" ? textEncoder.encode(data) : data;
  const digest = await crypto.subtle.digest("SHA-256", input);
  return new Uint8Array(digest);
}

export async function sha256Hex(data: Uint8Array | string): Promise<string> {
  return bytesToHex(await sha256Bytes(data));
}

export async function hmacSha256Bytes(
  secret: Uint8Array | string,
  data: Uint8Array | string
): Promise<Uint8Array> {
  const keyBytes = typeof secret === "string" ? textEncoder.encode(secret) : secret;
  const msgBytes = typeof data === "string" ? textEncoder.encode(data) : data;
  const key = await crypto.subtle.importKey(
    "raw",
    keyBytes,
    { name: "HMAC", hash: "SHA-256" },
    false,
    ["sign"]
  );
  const sig = await crypto.subtle.sign("HMAC", key, msgBytes);
  return new Uint8Array(sig);
}

export async function hmacSha256Hex(secret: string, data: string): Promise<string> {
  return bytesToHex(await hmacSha256Bytes(secret, data));
}

export async function importEd25519PrivateKey(pkcs8B64Url: string): Promise<CryptoKey> {
  const der = b64urlDecode(pkcs8B64Url);
  return crypto.subtle.importKey("pkcs8", der, { name: "Ed25519" }, false, ["sign"]);
}

export async function importEd25519PublicKey(rawB64Url: string): Promise<CryptoKey> {
  const raw = b64urlDecode(rawB64Url);
  if (raw.length !== 32) {
    throw new Error(`Invalid Ed25519 public key length: ${raw.length}`);
  }
  return crypto.subtle.importKey("raw", raw, { name: "Ed25519" }, false, ["verify"]);
}

export async function ed25519Sign(
  privateKey: CryptoKey,
  message: Uint8Array | string
): Promise<string> {
  const msgBytes = typeof message === "string" ? textEncoder.encode(message) : message;
  const sig = await crypto.subtle.sign("Ed25519", privateKey, msgBytes);
  return b64urlEncode(new Uint8Array(sig));
}

export async function ed25519Verify(
  publicKey: CryptoKey,
  message: Uint8Array | string,
  signatureB64Url: string
): Promise<boolean> {
  if (!isValidB64urlNoPad(signatureB64Url, 64)) {
    return false;
  }
  const sigBytes = b64urlDecode(signatureB64Url);
  const msgBytes = typeof message === "string" ? textEncoder.encode(message) : message;
  return crypto.subtle.verify("Ed25519", publicKey, sigBytes, msgBytes);
}

export async function signCanonicalPayload<T extends object>(
  privateKeyPkcs8B64Url: string,
  payload: T
): Promise<{ payload: T; signature_b64: string }> {
  const key = await importEd25519PrivateKey(privateKeyPkcs8B64Url);
  const canonical = canonicalJson(payload);
  const signature_b64 = await ed25519Sign(key, canonical);
  return { payload, signature_b64 };
}

export async function signLicenseCredential(
  privateKeyPkcs8B64Url: string,
  payload: SignedLicenseCredential["payload"]
): Promise<SignedLicenseCredential> {
  return signCanonicalPayload(privateKeyPkcs8B64Url, payload);
}

export async function signTermsManifest(
  privateKeyPkcs8B64Url: string,
  payload: SignedTermsManifest["payload"]
): Promise<SignedTermsManifest> {
  return signCanonicalPayload(privateKeyPkcs8B64Url, payload);
}

// ============================================================================
// Password Hashing (PBKDF2-SHA256)
// Cloudflare Workers workerd caps a single deriveBits PBKDF2 call at 100,000
// iterations. To achieve >= 310,000 total PBKDF2-SHA256 iterations portably
// across workerd and Node.js while also remaining compatible with standard
// single-round `pbkdf2_sha256$<iters>$<salt>$<hash>` (<= 100,000), we support:
//   - `pbkdf2_sha256_iter$<totalIters>$<salt_b64u>$<hash_b64u>` (default: 400,000
//     iterations via 4 domain-separated 100,000-iteration PBKDF2-SHA256 rounds XORed)
//   - `pbkdf2_sha256$<iters>$<salt_b64u>$<hash_b64u>` (direct PBKDF2-SHA256)
// ============================================================================

export const WORKERD_MAX_PBKDF2_ITERS = 100_000;
export const DEFAULT_PBKDF2_TOTAL_ITERS = 400_000;

async function derivePbkdf2Chunk(
  passwordKey: CryptoKey,
  saltBytes: Uint8Array,
  iterations: number
): Promise<Uint8Array> {
  const bits = await crypto.subtle.deriveBits(
    {
      name: "PBKDF2",
      hash: "SHA-256",
      salt: saltBytes,
      iterations,
    },
    passwordKey,
    256
  );
  return new Uint8Array(bits);
}

async function deriveIteratedPbkdf2(
  password: string,
  saltBytes: Uint8Array,
  totalIterations: number
): Promise<Uint8Array> {
  const passwordKey = await crypto.subtle.importKey(
    "raw",
    textEncoder.encode(password),
    "PBKDF2",
    false,
    ["deriveBits"]
  );

  if (totalIterations <= WORKERD_MAX_PBKDF2_ITERS) {
    return derivePbkdf2Chunk(passwordKey, saltBytes, totalIterations);
  }

  const rounds = Math.ceil(totalIterations / WORKERD_MAX_PBKDF2_ITERS);
  const acc = new Uint8Array(32);
  let remaining = totalIterations;

  for (let r = 0; r < rounds; r++) {
    const iters = Math.min(WORKERD_MAX_PBKDF2_ITERS, remaining);
    remaining -= iters;
    const roundSalt = new Uint8Array(saltBytes.length + 4);
    roundSalt.set(saltBytes, 0);
    roundSalt[saltBytes.length] = (r >>> 24) & 0xff;
    roundSalt[saltBytes.length + 1] = (r >>> 16) & 0xff;
    roundSalt[saltBytes.length + 2] = (r >>> 8) & 0xff;
    roundSalt[saltBytes.length + 3] = r & 0xff;

    const part = await derivePbkdf2Chunk(passwordKey, roundSalt, iters);
    for (let j = 0; j < 32; j++) {
      acc[j] = acc[j]! ^ part[j]!;
    }
  }
  return acc;
}

export async function hashPassword(
  password: string,
  totalIterations = DEFAULT_PBKDF2_TOTAL_ITERS
): Promise<string> {
  if (!password || password.length < 8) {
    throw new Error("Password must be at least 8 characters");
  }
  const salt = crypto.getRandomValues(new Uint8Array(16));
  const derived = await deriveIteratedPbkdf2(password, salt, totalIterations);
  const scheme =
    totalIterations > WORKERD_MAX_PBKDF2_ITERS ? "pbkdf2_sha256_iter" : "pbkdf2_sha256";
  return `${scheme}$${totalIterations}$${b64urlEncode(salt)}$${b64urlEncode(derived)}`;
}

export async function verifyPassword(password: string, storedHash: string): Promise<boolean> {
  const parts = storedHash.split("$");
  if (parts.length !== 4) {
    return false;
  }
  const [scheme, itersStr, saltStr, hashStr] = parts;
  if (scheme !== "pbkdf2_sha256_iter" && scheme !== "pbkdf2_sha256") {
    return false;
  }
  const iters = Number(itersStr);
  if (!Number.isInteger(iters) || iters < 10_000 || iters > 5_000_000) {
    return false;
  }
  if (!saltStr || !hashStr) {
    return false;
  }
  try {
    const salt = b64urlDecode(saltStr);
    const expected = b64urlDecode(hashStr);
    if (salt.length < 8 || expected.length !== 32) {
      return false;
    }
    if (scheme === "pbkdf2_sha256" && iters > WORKERD_MAX_PBKDF2_ITERS) {
      // Attempt direct WebCrypto first; if workerd rejects >100k, fail safely instead of crashing
      const passwordKey = await crypto.subtle.importKey(
        "raw",
        textEncoder.encode(password),
        "PBKDF2",
        false,
        ["deriveBits"]
      );
      const derived = await derivePbkdf2Chunk(passwordKey, salt, iters);
      return timingSafeEqual(derived, expected);
    }
    const derived = await deriveIteratedPbkdf2(password, salt, iters);
    return timingSafeEqual(derived, expected);
  } catch {
    return false;
  }
}

// ============================================================================
// Activation Code Generation & Verification (128-bit CSPRNG + Crockford Base32)
// Format: TP-XXXXX-XXXXX-XXXXX-XXXXX-XXXXX-XXX (26 payload + 2 checksum = 28)
// ============================================================================

function encodeCrockford128Bits(bytes16: Uint8Array): string {
  if (bytes16.length !== 16) {
    throw new Error("Expected 16 bytes for 128-bit activation code");
  }
  let buffer = 0;
  let bitsLeft = 0;
  let out = "";
  for (let i = 0; i < bytes16.length; i++) {
    buffer = (buffer << 8) | bytes16[i]!;
    bitsLeft += 8;
    while (bitsLeft >= 5) {
      bitsLeft -= 5;
      const idx = (buffer >>> bitsLeft) & 0x1f;
      out += CROCKFORD_ALPHABET[idx]!;
    }
  }
  if (bitsLeft > 0) {
    const idx = (buffer << (5 - bitsLeft)) & 0x1f;
    out += CROCKFORD_ALPHABET[idx]!;
  }
  return out; // 26 chars (26 * 5 = 130 bits, 128 random + 2 zero-pad bits)
}

async function computeCodeChecksum(body26: string): Promise<string> {
  const digest = await sha256Bytes(`TP-CODE-V1:${body26}`);
  const val = ((digest[0]! << 8) | digest[1]!) & 0x3ff; // 10 bits -> 2 Crockford chars
  return CROCKFORD_ALPHABET[(val >>> 5) & 0x1f]! + CROCKFORD_ALPHABET[val & 0x1f]!;
}

export function formatActivationCode(raw28: string): string {
  return `TP-${raw28.slice(0, 5)}-${raw28.slice(5, 10)}-${raw28.slice(10, 15)}-${raw28.slice(15, 20)}-${raw28.slice(20, 25)}-${raw28.slice(25, 28)}`;
}

export async function generateActivationCode(): Promise<{
  code: string;
  codePrefix: string;
}> {
  const entropy = crypto.getRandomValues(new Uint8Array(16));
  const body26 = encodeCrockford128Bits(entropy);
  const checksum2 = await computeCodeChecksum(body26);
  const code = formatActivationCode(body26 + checksum2);
  return {
    code,
    codePrefix: code.slice(0, 5), // e.g. "TP-A1"
  };
}

export async function canonicalizeActivationCode(input: string): Promise<string | null> {
  const normalized = input
    .trim()
    .toUpperCase()
    .replace(/[\s-]+/g, "");
  if (!normalized.startsWith("TP")) {
    return null;
  }
  const raw = normalized
    .slice(2)
    .replace(/O/g, "0")
    .replace(/[IL]/g, "1");
  if (raw.length !== 28) {
    return null;
  }
  for (let i = 0; i < raw.length; i++) {
    if (!CROCKFORD_ALPHABET.includes(raw[i]!)) {
      return null;
    }
  }
  const body26 = raw.slice(0, 26);
  const givenChecksum = raw.slice(26, 28);
  const expectedChecksum = await computeCodeChecksum(body26);
  if (!timingSafeEqualStr(givenChecksum, expectedChecksum)) {
    return null;
  }
  return formatActivationCode(raw);
}

export function maskActivationCodePrefix(codePrefix: string): string {
  const clean = codePrefix.startsWith("TP-") ? codePrefix : `TP-${codePrefix}`;
  const tail = clean.slice(3, 5).padEnd(2, "*");
  return `TP-${tail}***-*****-*****-*****-*****-***`;
}

// ============================================================================
// TOTP (RFC 6238: SHA-1, 30s period, 6 digits, +/- 1 window) & AES-GCM
// ============================================================================

export function base32Encode(bytes: Uint8Array): string {
  let buffer = 0;
  let bitsLeft = 0;
  let out = "";
  for (let i = 0; i < bytes.length; i++) {
    buffer = (buffer << 8) | bytes[i]!;
    bitsLeft += 8;
    while (bitsLeft >= 5) {
      bitsLeft -= 5;
      out += RFC4648_B32_ALPHABET[(buffer >>> bitsLeft) & 0x1f]!;
    }
  }
  if (bitsLeft > 0) {
    out += RFC4648_B32_ALPHABET[(buffer << (5 - bitsLeft)) & 0x1f]!;
  }
  return out;
}

export function base32Decode(text: string): Uint8Array {
  const cleaned = text.trim().toUpperCase().replace(/=+$/g, "").replace(/\s+/g, "");
  let buffer = 0;
  let bitsLeft = 0;
  const out: number[] = [];
  for (let i = 0; i < cleaned.length; i++) {
    const idx = RFC4648_B32_ALPHABET.indexOf(cleaned[i]!);
    if (idx === -1) {
      throw new Error("Invalid Base32 character");
    }
    buffer = (buffer << 5) | idx;
    bitsLeft += 5;
    if (bitsLeft >= 8) {
      bitsLeft -= 8;
      out.push((buffer >>> bitsLeft) & 0xff);
    }
  }
  return new Uint8Array(out);
}

export function generateTotpSecretB32(): string {
  return base32Encode(crypto.getRandomValues(new Uint8Array(20)));
}

export function buildOtpAuthUri(secretB32: string, username: string, issuer = "TankPilot"): string {
  const label = encodeURIComponent(`${issuer}:${username}`);
  const iss = encodeURIComponent(issuer);
  return `otpauth://totp/${label}?secret=${secretB32}&issuer=${iss}&algorithm=SHA1&digits=6&period=30`;
}

export async function generateTotpCode(
  secretB32: string,
  timestampMs = Date.now(),
  stepOffset = 0
): Promise<string> {
  const secretBytes = base32Decode(secretB32);
  const step = Math.floor(timestampMs / 1000 / 30) + stepOffset;
  const counter = new Uint8Array(8);
  let val = BigInt(step);
  for (let i = 7; i >= 0; i--) {
    counter[i] = Number(val & 0xffn);
    val >>= 8n;
  }
  const key = await crypto.subtle.importKey(
    "raw",
    secretBytes,
    { name: "HMAC", hash: "SHA-1" },
    false,
    ["sign"]
  );
  const hmac = new Uint8Array(await crypto.subtle.sign("HMAC", key, counter));
  const offset = hmac[hmac.length - 1]! & 0x0f;
  const binary =
    ((hmac[offset]! & 0x7f) << 24) |
    ((hmac[offset + 1]! & 0xff) << 16) |
    ((hmac[offset + 2]! & 0xff) << 8) |
    (hmac[offset + 3]! & 0xff);
  const otp = binary % 1_000_000;
  return otp.toString().padStart(6, "0");
}

export async function verifyTotpCode(
  secretB32: string,
  code: string,
  timestampMs = Date.now(),
  window = 1
): Promise<boolean> {
  const trimmed = code.trim();
  if (!/^\d{6}$/.test(trimmed)) {
    return false;
  }
  let valid = false;
  for (let offset = -window; offset <= window; offset++) {
    const expected = await generateTotpCode(secretB32, timestampMs, offset);
    if (timingSafeEqualStr(trimmed, expected)) {
      valid = true;
    }
  }
  return valid;
}

async function importAesGcmKey(adminDataKeyStr: string): Promise<CryptoKey> {
  let rawKey: Uint8Array;
  if (isValidB64urlNoPad(adminDataKeyStr, 32)) {
    rawKey = b64urlDecode(adminDataKeyStr);
  } else {
    rawKey = await sha256Bytes(adminDataKeyStr);
  }
  return crypto.subtle.importKey("raw", rawKey, { name: "AES-GCM" }, false, [
    "encrypt",
    "decrypt",
  ]);
}

export async function encryptAesGcm(adminDataKeyStr: string, plaintext: string): Promise<string> {
  const key = await importAesGcmKey(adminDataKeyStr);
  const iv = crypto.getRandomValues(new Uint8Array(12));
  const ct = await crypto.subtle.encrypt(
    { name: "AES-GCM", iv },
    key,
    textEncoder.encode(plaintext)
  );
  return `v1$${b64urlEncode(iv)}$${b64urlEncode(new Uint8Array(ct))}`;
}

export async function decryptAesGcm(adminDataKeyStr: string, encoded: string): Promise<string> {
  const parts = encoded.split("$");
  if (parts.length !== 3 || parts[0] !== "v1" || !parts[1] || !parts[2]) {
    throw new Error("Invalid AES-GCM ciphertext format");
  }
  const key = await importAesGcmKey(adminDataKeyStr);
  const iv = b64urlDecode(parts[1]);
  const ct = b64urlDecode(parts[2]);
  const pt = await crypto.subtle.decrypt({ name: "AES-GCM", iv }, key, ct);
  return textDecoder.decode(pt);
}

export function generateOpaqueTokenHex(byteLen = 32): string {
  return bytesToHex(crypto.getRandomValues(new Uint8Array(byteLen)));
}

export async function hashIpAddress(ip: string | null | undefined): Promise<string> {
  const normalized = (ip ?? "unknown").trim() || "unknown";
  return (await sha256Hex(`tp-ip:${normalized}`)).slice(0, 32);
}
