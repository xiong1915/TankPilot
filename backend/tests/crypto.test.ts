import fs from "node:fs";
import path from "node:path";
import { execFileSync } from "node:child_process";
import { describe, expect, it } from "vitest";
import {
  b64urlDecode,
  b64urlEncode,
  canonicalizeActivationCode,
  canonicalJson,
  decryptAesGcm,
  ed25519Sign,
  ed25519Verify,
  encryptAesGcm,
  generateActivationCode,
  generateTotpCode,
  generateTotpSecretB32,
  hashPassword,
  hmacSha256Hex,
  importEd25519PrivateKey,
  importEd25519PublicKey,
  isValidB64urlNoPad,
  maskActivationCodePrefix,
  sha256Hex,
  verifyPassword,
  verifyTotpCode,
} from "../src/crypto.js";

describe("crypto primitives", () => {
  it("encodes and decodes strict Base64url without padding", () => {
    const raw = new Uint8Array([0, 1, 2, 250, 251, 252, 253, 254, 255]);
    const enc = b64urlEncode(raw);
    expect(enc).not.toContain("=");
    expect(enc).not.toContain("+");
    expect(enc).not.toContain("/");
    expect(isValidB64urlNoPad(enc, raw.length)).toBe(true);
    expect(b64urlDecode(enc)).toEqual(raw);

    expect(() => b64urlDecode(`${enc}=`)).toThrow();
    expect(() => b64urlDecode("abc+def/")).toThrow();
    expect(isValidB64urlNoPad(`${enc}=`)).toBe(false);
  });

  it("produces canonical UTF-8 JSON identical to Python json.dumps", () => {
    const sample = {
      z: 1,
      a: "《TankPilot 用户服务协议与全面免责声明》",
      m: { d: true, b: [3, 1, { y: "中文", x: null }], a: false },
      u: undefined,
    };
    const jsCanonical = canonicalJson(sample);
    expect(jsCanonical).toBe(
      '{"a":"《TankPilot 用户服务协议与全面免责声明》","m":{"a":false,"b":[3,1,{"x":null,"y":"中文"}],"d":true},"z":1}'
    );

    const venvPython = path.resolve(process.cwd(), "..", ".venv", "Scripts", "python.exe");
    if (fs.existsSync(venvPython)) {
      const pySample = {
        z: 1,
        a: "《TankPilot 用户服务协议与全面免责声明》",
        m: { d: true, b: [3, 1, { y: "中文", x: null }], a: false },
      };
      const pyOut = execFileSync(
        venvPython,
        [
          "-c",
          "import json,sys; print(json.dumps(json.loads(sys.stdin.read()), sort_keys=True, separators=(',', ':'), ensure_ascii=False), end='')",
        ],
        {
          input: JSON.stringify(pySample),
          encoding: "utf8",
          windowsHide: true,
        }
      );
      expect(jsCanonical).toBe(pyOut);
    }
  });

  it("signs and verifies Ed25519 PKCS#8 / raw public keys", async () => {
    const kp = (await crypto.subtle.generateKey(
      { name: "Ed25519" },
      true,
      ["sign", "verify"]
    )) as CryptoKeyPair;
    const pkcs8 = new Uint8Array((await crypto.subtle.exportKey("pkcs8", kp.privateKey)) as ArrayBuffer);
    const rawPub = new Uint8Array((await crypto.subtle.exportKey("raw", kp.publicKey)) as ArrayBuffer);

    const privB64u = b64urlEncode(pkcs8);
    const pubB64u = b64urlEncode(rawPub);

    const priv = await importEd25519PrivateKey(privB64u);
    const pub = await importEd25519PublicKey(pubB64u);

    const msg = "POST\n/api/v1/client/activate\n1735034400\nabcdef1234567890\n" + (await sha256Hex("{}"));
    const sig = await ed25519Sign(priv, msg);
    expect(isValidB64urlNoPad(sig, 64)).toBe(true);
    expect(await ed25519Verify(pub, msg, sig)).toBe(true);
    expect(await ed25519Verify(pub, msg + "x", sig)).toBe(false);

    // Cross-check with M0 dev keys if present
    const devKeysPath = path.resolve(process.cwd(), "..", ".dev_keys", "dev_keys.json");
    if (fs.existsSync(devKeysPath)) {
      const bundle = JSON.parse(fs.readFileSync(devKeysPath, "utf8")) as {
        license: { private_pkcs8_b64u: string; public_raw_b64u: string };
      };
      const devPriv = await importEd25519PrivateKey(bundle.license.private_pkcs8_b64u);
      const devPub = await importEd25519PublicKey(bundle.license.public_raw_b64u);
      const devSig = await ed25519Sign(devPriv, '{"hello":"world"}');
      expect(await ed25519Verify(devPub, '{"hello":"world"}', devSig)).toBe(true);
    }
  });

  it("hashes and verifies passwords with >= 310000 PBKDF2-SHA256 iterations", async () => {
    const hash400k = await hashPassword("SuperSecret!2026");
    expect(hash400k.startsWith("pbkdf2_sha256_iter$400000$")).toBe(true);
    expect(await verifyPassword("SuperSecret!2026", hash400k)).toBe(true);
    expect(await verifyPassword("WrongPassword!2026", hash400k)).toBe(false);

    const hash100k = await hashPassword("AnotherPass!2026", 100_000);
    expect(hash100k.startsWith("pbkdf2_sha256$100000$")).toBe(true);
    expect(await verifyPassword("AnotherPass!2026", hash100k)).toBe(true);
    expect(await verifyPassword("Wrong", hash100k)).toBe(false);
  });

  it("generates, canonicalizes, masks, and validates 128-bit Crockford activation codes", async () => {
    const seen = new Set<string>();
    for (let i = 0; i < 20; i++) {
      const { code, codePrefix } = await generateActivationCode();
      expect(code).toMatch(
        /^TP-[0-9A-HJKMNP-TV-Z]{5}-[0-9A-HJKMNP-TV-Z]{5}-[0-9A-HJKMNP-TV-Z]{5}-[0-9A-HJKMNP-TV-Z]{5}-[0-9A-HJKMNP-TV-Z]{5}-[0-9A-HJKMNP-TV-Z]{3}$/
      );
      expect(codePrefix).toBe(code.slice(0, 5));
      expect(seen.has(code)).toBe(false);
      seen.add(code);

      // Canonicalization tolerates lowercase, missing hyphens, and Crockford O/I/L aliases
      const messed = code
        .toLowerCase()
        .replace(/-/g, "")
        .replace(/0/g, "o")
        .replace(/1/g, "l");
      expect(await canonicalizeActivationCode(messed)).toBe(code);

      // Tampering a single character fails checksum
      const lastChar = code.at(-1)!;
      const altChar = lastChar === "0" ? "1" : "0";
      const tampered = code.slice(0, -1) + altChar;
      expect(await canonicalizeActivationCode(tampered)).toBeNull();

      const masked = maskActivationCodePrefix(codePrefix);
      expect(masked).toContain("***-*****");
      expect(masked.length).toBe(code.length);
    }

    const hmac1 = await hmacSha256Hex("secret-key", "TP-00000-00000-00000-00000-00000-000");
    const hmac2 = await hmacSha256Hex("secret-key", "TP-00000-00000-00000-00000-00000-000");
    expect(hmac1).toBe(hmac2);
    expect(hmac1).toMatch(/^[0-9a-f]{64}$/);
  });

  it("computes and verifies RFC 6238 TOTP and AES-GCM secrets", async () => {
    const secret = generateTotpSecretB32();
    const now = 1_735_034_400_000;
    const codeNow = await generateTotpCode(secret, now, 0);
    const codePrev = await generateTotpCode(secret, now, -1);
    const codeFar = await generateTotpCode(secret, now, 3);

    expect(codeNow).toMatch(/^\d{6}$/);
    expect(await verifyTotpCode(secret, codeNow, now, 1)).toBe(true);
    expect(await verifyTotpCode(secret, codePrev, now, 1)).toBe(true);
    if (codeFar !== codeNow && codeFar !== codePrev) {
      expect(await verifyTotpCode(secret, codeFar, now, 1)).toBe(false);
    }

    const dataKey = b64urlEncode(crypto.getRandomValues(new Uint8Array(32)));
    const enc = await encryptAesGcm(dataKey, secret);
    expect(enc.startsWith("v1$")).toBe(true);
    expect(await decryptAesGcm(dataKey, enc)).toBe(secret);
    await expect(decryptAesGcm(dataKey, enc.slice(0, -2) + "AA")).rejects.toThrow();
  });
});
