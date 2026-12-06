/**
 * The owner, for the browser tests. DFTPS answers only its owner, so the tests
 * sign in once (auth.setup.ts) and every other test reuses that session.
 *
 * The owner must exist with a password and authenticator secret the tests
 * know. CI creates one:
 *
 *   DFTPS_OWNER_PASSWORD=... DFTPS_OWNER_TOTP_SECRET=... \
 *     python -m services.api_gateway.app.owner create --from-env
 */
import { createHmac } from "node:crypto";

export const AUTH_FILE = "e2e/.auth/owner.json";
const PERIOD_MS = 30_000;

export function ownerCredentials(): { password: string; secret: string } {
  const password = process.env.DFTPS_OWNER_PASSWORD;
  const secret = process.env.DFTPS_OWNER_TOTP_SECRET;
  if (!password || !secret) {
    throw new Error(
      "Set DFTPS_OWNER_PASSWORD and DFTPS_OWNER_TOTP_SECRET to the owner's password and " +
        "authenticator secret (see e2e/owner.ts).",
    );
  }
  return { password, secret };
}

function base32Decode(text: string): Buffer {
  const alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZ234567";
  let bits = "";
  for (const char of text.replace(/[\s=]/g, "").toUpperCase()) {
    const value = alphabet.indexOf(char);
    if (value < 0) throw new Error("DFTPS_OWNER_TOTP_SECRET is not base32");
    bits += value.toString(2).padStart(5, "0");
  }
  const bytes: number[] = [];
  for (let i = 0; i + 8 <= bits.length; i += 8) bytes.push(parseInt(bits.slice(i, i + 8), 2));
  return Buffer.from(bytes);
}

/** RFC 6238: HMAC-SHA1 over the 30-second step, 6 digits (what the apps show). */
export function totp(secret: string, at: number = Date.now()): string {
  const counter = Buffer.alloc(8);
  counter.writeBigUInt64BE(BigInt(Math.floor(at / PERIOD_MS)));
  const digest = createHmac("sha1", base32Decode(secret)).update(counter).digest();
  const offset = digest[digest.length - 1] & 0x0f;
  return String((digest.readUInt32BE(offset) & 0x7fffffff) % 1_000_000).padStart(6, "0");
}

/** Milliseconds until the next code: each code signs in only once. */
export function msUntilNextCode(at: number = Date.now()): number {
  return PERIOD_MS - (at % PERIOD_MS) + 250;
}
