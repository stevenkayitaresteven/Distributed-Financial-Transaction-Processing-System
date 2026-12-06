/**
 * The owner's sign-in. DFTPS is private: it has one user, its owner, and the
 * dashboard shows nothing until the gateway says this browser is signed in as
 * them. The session lives in an HttpOnly cookie that page scripts cannot read;
 * this module only ever sees whether it is valid.
 */
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import type { QueryClient } from "@tanstack/react-query";
import { Activity, KeyRound, LockKeyhole, RefreshCw, SquareTerminal, WifiOff } from "lucide-react";
import type { LucideIcon } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { FormEvent, ReactNode } from "react";

import { Button, Field } from "@/components/ui/controls";
import { ApiError, request } from "@/lib/api";

export interface AuthSession {
  owner_exists: boolean;
  authenticated: boolean;
  via: "session" | "token" | null;
  expires_at: string | null;
}

export const SESSION_KEY = ["auth", "session"] as const;

export const authApi = {
  session: (signal?: AbortSignal) => request<AuthSession>("/v1/auth/session", { signal }),
  login: (password: string, code: string) =>
    request<AuthSession>("/v1/auth/login", { method: "POST", body: { password, code } }),
  logout: () => request<null>("/v1/auth/logout", { method: "POST" }),
};

const SIGNED_OUT: AuthSession = { owner_exists: true, authenticated: false, via: null, expires_at: null };

/** Six digits, from whatever was typed or pasted ("123 456", "123-456"). */
export function cleanCode(text: string): string {
  return text.replace(/\D/g, "").slice(0, 6);
}

/**
 * Any 401 from the gateway means this browser is no longer signed in (the
 * session expired or was ended elsewhere): show the sign-in form again.
 */
export function handleUnauthorized(queryClient: QueryClient, error: unknown): void {
  if (!(error instanceof ApiError) || error.status !== 401) return;
  const current = queryClient.getQueryData<AuthSession>(SESSION_KEY);
  if (current?.authenticated) queryClient.setQueryData<AuthSession>(SESSION_KEY, SIGNED_OUT);
}

/** Sign out here: end the session on the gateway and forget every cached answer. */
export function useSignOut() {
  const queryClient = useQueryClient();
  return useMutation({
    mutationFn: authApi.logout,
    onSettled: () => queryClient.setQueryData<AuthSession>(SESSION_KEY, SIGNED_OUT),
  });
}

/** Renders its children only for the signed-in owner; otherwise the sign-in screen. */
export function AuthGate({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const session = useQuery({
    queryKey: SESSION_KEY,
    queryFn: ({ signal }) => authApi.session(signal),
    staleTime: Infinity, // changes only by signing in or out, or by a 401
  });
  const authenticated = session.data?.authenticated === true;

  // Signed out: drop what the pages had loaded, so none of it lingers in memory.
  useEffect(() => {
    if (!authenticated) queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== "auth" });
  }, [authenticated, queryClient]);

  if (session.isPending) return <Splash />;
  if (!session.data) {
    const error = session.error;
    return (
      <AuthScreen icon={WifiOff} title="DFTPS is not answering">
        <p className="text-[13px] text-ink-2">
          {error instanceof ApiError && error.status !== 0
            ? ApiError.describe(error.status, error.detail)
            : "The API gateway cannot be reached. Is DFTPS running? Start it with make up."}
        </p>
        <Button icon={RefreshCw} onClick={() => void session.refetch()} loading={session.isFetching} className="mt-5">
          Try again
        </Button>
      </AuthScreen>
    );
  }
  if (!session.data.owner_exists) return <SetUpOwner onCheck={() => void session.refetch()} checking={session.isFetching} />;
  if (!authenticated) return <SignIn />;
  return <>{children}</>;
}

function Splash() {
  return (
    <div className="grid min-h-dvh place-items-center" aria-busy="true" aria-label="Loading">
      <Activity className="size-6 animate-pulse text-accent" aria-hidden />
    </div>
  );
}

function AuthScreen({
  icon: Icon,
  title,
  subtitle,
  children,
}: {
  icon: LucideIcon;
  title: string;
  subtitle?: string;
  children: ReactNode;
}) {
  return (
    <main className="grid min-h-dvh place-items-center px-4 py-10">
      <div className="w-full max-w-sm">
        <div className="mb-6 flex items-center gap-2.5">
          <span className="grid size-9 place-items-center rounded-lg border border-accent/30 bg-accent/10">
            <Activity className="size-4 text-accent" strokeWidth={2.5} aria-hidden />
          </span>
          <span className="leading-tight">
            <span className="block text-[15px] font-bold tracking-tight text-ink">DFTPS</span>
            <span className="block text-[10px] font-medium tracking-wide text-ink-3">Private · owner only</span>
          </span>
        </div>
        <section className="rounded-xl border border-line bg-surface p-6 shadow-[0_1px_0_0_rgba(255,255,255,0.02)_inset]">
          <div className="mb-4 flex items-start gap-3">
            <Icon className="mt-0.5 size-5 shrink-0 text-accent" aria-hidden />
            <div>
              <h1 className="text-base font-semibold text-ink">{title}</h1>
              {subtitle && <p className="mt-0.5 text-xs text-ink-2">{subtitle}</p>}
            </div>
          </div>
          {children}
        </section>
      </div>
    </main>
  );
}

function SetUpOwner({ onCheck, checking }: { onCheck: () => void; checking: boolean }) {
  return (
    <AuthScreen icon={SquareTerminal} title="Create the owner first" subtitle="DFTPS has no owner yet.">
      <p className="text-[13px] text-ink-2">
        The owner is DFTPS's only account. It is created on this computer, never from a web page. In the DFTPS
        folder, run:
      </p>
      <pre className="mt-3 rounded-md border border-line bg-page px-3 py-2 font-mono text-[13px] text-ink">
        make owner
      </pre>
      <p className="mt-3 text-xs text-ink-3">
        It asks for a password and links an authenticator app on your phone. Then come back here.
      </p>
      <Button variant="primary" icon={RefreshCw} onClick={onCheck} loading={checking} className="mt-5 w-full">
        Done, sign in
      </Button>
    </AuthScreen>
  );
}

function SignIn() {
  const queryClient = useQueryClient();
  const [password, setPassword] = useState("");
  const [code, setCode] = useState("");
  const codeInput = useRef<HTMLInputElement>(null);
  const login = useMutation({
    mutationFn: () => authApi.login(password, code),
    onSuccess: (session) => {
      setPassword("");
      queryClient.setQueryData<AuthSession>(SESSION_KEY, session);
    },
    onError: (error) => {
      setCode("");
      codeInput.current?.focus();
      // 409: the owner was deleted (make owner-reset) while this page was open.
      if (error instanceof ApiError && error.status === 409) void queryClient.invalidateQueries({ queryKey: SESSION_KEY });
    },
  });

  const submit = (event: FormEvent) => {
    event.preventDefault();
    if (!login.isPending) login.mutate();
  };
  const message =
    login.error instanceof ApiError && login.error.status !== 0
      ? login.error.message
      : login.error
        ? "The API gateway cannot be reached. Is DFTPS running?"
        : null;

  return (
    <AuthScreen icon={LockKeyhole} title="Sign in" subtitle="With your password and the code from your authenticator app.">
      <form onSubmit={submit} className="flex flex-col gap-4" noValidate>
        {/* Lets password managers file the password under one name. */}
        <input type="text" name="username" autoComplete="username" value="owner" readOnly hidden />
        <Field label="Password" htmlFor="owner-password">
          <input
            id="owner-password"
            name="password"
            type="password"
            autoComplete="current-password"
            className="input"
            value={password}
            onChange={(e) => setPassword(e.target.value)}
            autoFocus
            required
          />
        </Field>
        <Field label="6-digit code" htmlFor="owner-code" hint="It changes every 30 seconds.">
          <input
            id="owner-code"
            ref={codeInput}
            name="code"
            type="text"
            inputMode="numeric"
            autoComplete="one-time-code"
            placeholder="123456"
            className="input font-mono tracking-[0.3em]"
            value={code}
            onChange={(e) => setCode(cleanCode(e.target.value))}
            required
          />
        </Field>
        {message && (
          <p role="alert" className="rounded-md border border-critical/35 bg-critical/[0.08] px-3 py-2 text-xs text-critical-ink">
            {message}
          </p>
        )}
        <Button
          type="submit"
          variant="primary"
          icon={KeyRound}
          loading={login.isPending}
          disabled={!password || code.length !== 6}
          className="w-full"
        >
          Sign in
        </Button>
      </form>
      <p className="mt-5 border-t border-line pt-4 text-xs text-ink-3">
        Lost your phone or password? On this computer: <code className="font-mono text-ink-2">make owner-password</code>{" "}
        or <code className="font-mono text-ink-2">make owner-reset</code>.
      </p>
    </AuthScreen>
  );
}
