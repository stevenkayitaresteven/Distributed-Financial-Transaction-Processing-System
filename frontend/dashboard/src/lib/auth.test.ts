import { QueryClient } from "@tanstack/react-query";
import { describe, expect, it } from "vitest";

import { ApiError } from "@/lib/api";
import { cleanCode, handleUnauthorized, SESSION_KEY } from "@/lib/auth";
import type { AuthSession } from "@/lib/auth";

const signedIn: AuthSession = { owner_exists: true, authenticated: true, via: "session", expires_at: null };

describe("cleanCode", () => {
  it("keeps six digits from whatever was typed or pasted", () => {
    expect(cleanCode("123 456")).toBe("123456");
    expect(cleanCode("123-456")).toBe("123456");
    expect(cleanCode(" 98a7")).toBe("987");
    expect(cleanCode("12345678")).toBe("123456");
  });
});

describe("handleUnauthorized", () => {
  it("signs the dashboard out on a 401", () => {
    const client = new QueryClient();
    client.setQueryData(SESSION_KEY, signedIn);
    handleUnauthorized(client, new ApiError(401, "Sign in to DFTPS first.", null));
    expect(client.getQueryData<AuthSession>(SESSION_KEY)?.authenticated).toBe(false);
  });

  it("ignores every other error", () => {
    const client = new QueryClient();
    client.setQueryData(SESSION_KEY, signedIn);
    handleUnauthorized(client, new ApiError(403, "Cross-origin request refused.", null));
    handleUnauthorized(client, new ApiError(0, null, null));
    handleUnauthorized(client, new Error("boom"));
    expect(client.getQueryData<AuthSession>(SESSION_KEY)?.authenticated).toBe(true);
  });
});
