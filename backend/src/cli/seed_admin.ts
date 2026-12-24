import fs from "node:fs";
import path from "node:path";
import { pathToFileURL } from "node:url";
import {
  DEFAULT_PBKDF2_TOTAL_ITERS,
  encryptAesGcm,
  hashPassword,
} from "../crypto.js";

export interface SeedAdminOptions {
  id?: string;
  username: string;
  password: string;
  adminDataKey: string;
  totpSecretB32?: string | null;
  role?: string;
  iterations?: number;
}

function sqlStr(val: string | null): string {
  if (val === null) return "NULL";
  return `'${val.replace(/'/g, "''")}'`;
}

export async function generateSeedAdminSql(opts: SeedAdminOptions): Promise<{
  sql: string;
  id: string;
  username: string;
  totpEnabled: boolean;
}> {
  const id = opts.id ?? crypto.randomUUID();
  const passwordHash = await hashPassword(
    opts.password,
    opts.iterations ?? DEFAULT_PBKDF2_TOTAL_ITERS
  );
  const totpEnabled = Boolean(opts.totpSecretB32 && opts.totpSecretB32.trim());
  const totpSecretEnc = totpEnabled
    ? await encryptAesGcm(opts.adminDataKey, opts.totpSecretB32!.trim().toUpperCase())
    : null;
  const role = opts.role ?? "superadmin";
  const nowIso = new Date().toISOString();

  const sql = `INSERT INTO admin_users (id, username, password_hash, totp_secret_enc, totp_enabled, role, is_active, created_at)
VALUES (${sqlStr(id)}, ${sqlStr(opts.username)}, ${sqlStr(passwordHash)}, ${sqlStr(totpSecretEnc)}, ${totpEnabled ? 1 : 0}, ${sqlStr(role)}, 1, ${sqlStr(nowIso)})
ON CONFLICT(username) DO UPDATE SET
  password_hash = excluded.password_hash,
  totp_secret_enc = excluded.totp_secret_enc,
  totp_enabled = excluded.totp_enabled,
  role = excluded.role,
  is_active = 1;\n`;

  return { sql, id, username: opts.username, totpEnabled };
}

function readAdminDataKeyFromDevVars(): string | null {
  const candidates = [
    path.resolve(process.cwd(), ".dev.vars"),
    path.resolve(process.cwd(), "..", ".dev_keys", "worker.dev.vars"),
  ];
  for (const filePath of candidates) {
    if (!fs.existsSync(filePath)) continue;
    const content = fs.readFileSync(filePath, "utf8");
    for (const line of content.split(/\r?\n/)) {
      const trimmed = line.trim();
      if (!trimmed || trimmed.startsWith("#")) continue;
      if (trimmed.startsWith("ADMIN_DATA_KEY=")) {
        return trimmed.slice("ADMIN_DATA_KEY=".length).trim();
      }
    }
  }
  return null;
}

function parseCliArgs(argv: string[]): Record<string, string> {
  const args: Record<string, string> = {};
  for (let i = 0; i < argv.length; i++) {
    const token = argv[i]!;
    if (!token.startsWith("--")) continue;
    const key = token.slice(2);
    const next = argv[i + 1];
    if (next && !next.startsWith("--")) {
      args[key] = next;
      i++;
    } else {
      args[key] = "true";
    }
  }
  return args;
}

async function main(): Promise<void> {
  const args = parseCliArgs(process.argv.slice(2));
  const username = args["username"] ?? "admin";
  const password = args["password"] ?? process.env["SEED_ADMIN_PASSWORD"];
  if (!password?.trim() || password === "true") throw new Error("Missing SEED_ADMIN_PASSWORD");
  const totpSecretB32 = args["totp-secret"] ?? process.env["SEED_ADMIN_TOTP_SECRET"] ?? undefined;
  const adminDataKey =
    args["admin-data-key"] ??
    process.env["ADMIN_DATA_KEY"] ??
    readAdminDataKeyFromDevVars();

  if (!adminDataKey) {
    throw new Error(
      "Missing ADMIN_DATA_KEY (pass --admin-data-key, set ADMIN_DATA_KEY env, or generate .dev_keys/worker.dev.vars)"
    );
  }

  const res = await generateSeedAdminSql({
    username,
    password,
    adminDataKey,
    totpSecretB32,
  });

  if (args["out"]) {
    const outPath = path.resolve(args["out"]);
    fs.mkdirSync(path.dirname(outPath), { recursive: true });
    fs.writeFileSync(outPath, res.sql, "utf8");
    console.log(
      `Wrote seed SQL for admin '${res.username}' (totp_enabled=${res.totpEnabled}) to ${outPath}`
    );
  } else {
    process.stdout.write(res.sql);
  }
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) {
  main().catch((err) => {
    console.error(err instanceof Error ? err.message : String(err));
    process.exit(1);
  });
}
