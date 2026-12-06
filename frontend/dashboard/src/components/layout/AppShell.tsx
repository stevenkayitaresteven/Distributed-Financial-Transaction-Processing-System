import { clsx } from "clsx";
import { Activity, CircleUser, LogOut, Menu, Search, X } from "lucide-react";
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Link, NavLink, Outlet, useLocation, useNavigate } from "react-router";

import { statusSpec, TONE_DOT } from "@/components/ui/Badge";
import { ApiError, api } from "@/lib/api";
import { useSignOut } from "@/lib/auth";
import { isUuid } from "@/lib/format";
import { useLive } from "@/lib/live";
import { useRiskSummary, useSystemHealth } from "@/lib/queries";

import { NAV } from "./nav";

export function AppShell() {
  const [menuOpen, setMenuOpen] = useState(false);
  const location = useLocation();
  useEffect(() => setMenuOpen(false), [location.pathname]);

  return (
    <div className="min-h-dvh">
      <a
        href="#main"
        className="sr-only z-50 rounded bg-accent-strong px-3 py-2 text-white focus:not-sr-only focus:fixed focus:top-2 focus:left-2"
      >
        Skip to content
      </a>
      <TopBar onMenu={() => setMenuOpen((open) => !open)} menuOpen={menuOpen} />
      <div className="flex">
        <aside
          className={clsx(
            "fixed inset-y-0 top-14 left-0 z-30 w-60 shrink-0 border-r border-line bg-page/95 backdrop-blur transition-transform lg:sticky lg:h-[calc(100dvh-3.5rem)] lg:translate-x-0 lg:bg-page",
            menuOpen ? "translate-x-0" : "-translate-x-full",
          )}
        >
          <Sidebar />
        </aside>
        {menuOpen && (
          <button
            aria-label="Close menu"
            className="fixed inset-0 top-14 z-20 bg-black/50 lg:hidden"
            onClick={() => setMenuOpen(false)}
          />
        )}
        <main id="main" className="min-w-0 flex-1 px-4 py-6 sm:px-6 lg:px-8">
          <div className="mx-auto max-w-[1600px]">
            <Outlet />
          </div>
        </main>
      </div>
    </div>
  );
}

function TopBar({ onMenu, menuOpen }: { onMenu: () => void; menuOpen: boolean }) {
  return (
    <header className="sticky top-0 z-40 flex h-14 items-center gap-3 border-b border-line bg-page/90 px-3 backdrop-blur sm:px-4">
      <button
        className="grid size-9 place-items-center rounded-md text-ink-2 hover:bg-raised hover:text-ink lg:hidden"
        onClick={onMenu}
        aria-label={menuOpen ? "Close menu" : "Open menu"}
        aria-expanded={menuOpen}
      >
        {menuOpen ? <X className="size-5" /> : <Menu className="size-5" />}
      </button>
      <Link to="/" className="flex shrink-0 items-center gap-2.5 lg:w-[13.25rem]">
        <span className="grid size-8 place-items-center rounded-lg border border-accent/30 bg-accent/10">
          <Activity className="size-4 text-accent" strokeWidth={2.5} aria-hidden />
        </span>
        <span className="leading-tight">
          <span className="block text-[15px] font-bold tracking-tight text-ink">DFTPS</span>
          <span className="hidden text-[10px] font-medium tracking-wide text-ink-3 sm:block">
            Transaction Operations
          </span>
        </span>
      </Link>
      <GlobalSearch />
      <div className="ml-auto flex items-center gap-2 sm:gap-3">
        <LiveIndicator />
        <SystemStatusPill />
        <OwnerMenu />
      </div>
    </header>
  );
}

/** Who is signed in (always the owner: DFTPS has no other account) and the way out. */
function OwnerMenu() {
  const signOut = useSignOut();
  return (
    <div className="flex items-center gap-2 border-l border-line pl-2 sm:pl-3">
      <CircleUser className="hidden size-7 text-ink-3 md:block" strokeWidth={1.5} aria-hidden />
      <div className="hidden leading-tight md:block">
        <div className="text-xs font-medium text-ink">Owner</div>
        <div className="text-[10px] text-ink-3">Private · signed in</div>
      </div>
      <button
        type="button"
        onClick={() => signOut.mutate()}
        disabled={signOut.isPending}
        className="grid size-9 place-items-center rounded-md text-ink-2 hover:bg-raised hover:text-ink disabled:opacity-50"
        aria-label="Sign out"
        title="Sign out"
      >
        <LogOut className="size-4" aria-hidden />
      </button>
    </div>
  );
}

/** Account name, or any payment / account ID. "/" focuses it from anywhere. */
function GlobalSearch() {
  const navigate = useNavigate();
  const input = useRef<HTMLInputElement>(null);
  const [term, setTerm] = useState("");
  const [message, setMessage] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    const onKey = (e: KeyboardEvent) => {
      const target = e.target as HTMLElement | null;
      const typing = target && /^(INPUT|TEXTAREA|SELECT)$/.test(target.tagName);
      if (e.key === "/" && !typing) {
        e.preventDefault();
        input.current?.focus();
      }
    };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const submit = async (e: FormEvent) => {
    e.preventDefault();
    const value = term.trim();
    setMessage(null);
    if (!value) return;
    if (!isUuid(value)) {
      navigate(`/accounts?q=${encodeURIComponent(value)}`);
      return;
    }
    setBusy(true);
    try {
      for (const [lookup, path] of [
        [api.payment, "/payments/"],
        [api.account, "/accounts/"],
      ] as const) {
        try {
          await lookup(value);
          navigate(`${path}${value}`);
          setTerm("");
          return;
        } catch (error) {
          if (!(error instanceof ApiError && (error.status === 404 || error.status === 422))) throw error;
        }
      }
      setMessage("No payment or account has this ID");
    } catch (error) {
      setMessage(error instanceof Error ? error.message : "Search failed");
    } finally {
      setBusy(false);
    }
  };

  return (
    <form onSubmit={submit} className="relative hidden max-w-md flex-1 sm:block" role="search">
      <Search className="pointer-events-none absolute top-1/2 left-3 size-4 -translate-y-1/2 text-ink-3" aria-hidden />
      <input
        ref={input}
        value={term}
        onChange={(e) => {
          setTerm(e.target.value);
          setMessage(null);
        }}
        aria-label="Search accounts and payments"
        placeholder="Search owner, account or payment ID…"
        className="input h-9 bg-surface pr-10 pl-9"
      />
      <kbd className="pointer-events-none absolute top-1/2 right-2.5 -translate-y-1/2 rounded border border-line-strong px-1.5 text-[10px] text-ink-3">
        {busy ? "…" : "/"}
      </kbd>
      {message && (
        <p
          role="status"
          className="absolute top-11 left-0 rounded-md border border-line-strong bg-raised px-3 py-1.5 text-xs text-ink-2 shadow-lg"
        >
          {message}
        </p>
      )}
    </form>
  );
}

function LiveIndicator() {
  const live = useLive();
  const states = {
    open: { dot: "bg-good", text: "Live", detail: `${live.perMinute} events/min` },
    connecting: { dot: "bg-warn", text: "Connecting", detail: "event feed" },
    reconnecting: { dot: "bg-warn", text: "Reconnecting", detail: "event feed lost" },
    paused: { dot: "bg-ink-3", text: "Paused", detail: "live updates off" },
  } as const;
  const state = states[live.status];
  return (
    <Link
      to="/events"
      title={`Live event feed: ${state.text.toLowerCase()} (${state.detail})`}
      className="flex h-8 items-center gap-2 rounded-full border border-line bg-surface px-3 text-xs hover:border-line-strong"
    >
      <span className="relative flex size-2">
        {live.status === "open" && (
          <span className="absolute inline-flex size-full animate-ping rounded-full bg-good opacity-60" />
        )}
        <span className={clsx("relative inline-flex size-2 rounded-full", state.dot)} />
      </span>
      <span className="font-medium text-ink">{state.text}</span>
      <span className="hidden text-ink-3 xl:inline">{state.detail}</span>
    </Link>
  );
}

function SystemStatusPill() {
  const health = useSystemHealth();
  const status = health.data?.status ?? (health.isError ? "down" : "unknown");
  const spec = statusSpec(status);
  const Icon = spec.icon;
  const down = health.data
    ? Object.values(health.data.services).filter((s) => s.status !== "ok").length
    : 0;
  return (
    <Link
      to="/infrastructure"
      className="hidden h-8 items-center gap-1.5 rounded-full border border-line bg-surface px-3 text-xs hover:border-line-strong md:flex"
      title="Platform health (gateway, services, PostgreSQL, Redis)"
    >
      <Icon
        className={clsx(
          "size-3.5",
          spec.tone === "good" ? "text-good-ink" : spec.tone === "neutral" ? "text-ink-3" : "text-critical-ink",
        )}
        aria-hidden
      />
      <span className="font-medium text-ink">
        {status === "ok" ? "All systems operational" : status === "unknown" ? "Checking…" : spec.label}
      </span>
      {down > 0 && <span className="text-ink-3">· {down} down</span>}
    </Link>
  );
}

function Sidebar() {
  const risk = useRiskSummary(24);
  const health = useSystemHealth();
  const high = risk.data?.by_level.HIGH ?? 0;
  const medium = risk.data?.by_level.MEDIUM ?? 0;
  const healthStatus = health.data?.status ?? "unknown";

  return (
    <nav aria-label="Main" className="flex h-full flex-col overflow-y-auto px-3 py-4">
      {NAV.map((section) => (
        <div key={section.group} className="mb-5">
          <div className="label-caps mb-1.5 px-2.5">{section.group}</div>
          <ul className="space-y-0.5">
            {section.items.map((item) => (
              <li key={item.to}>
                <NavLink
                  to={item.to}
                  end={item.to === "/"}
                  className={({ isActive }) =>
                    clsx(
                      "group relative flex h-9 items-center gap-2.5 rounded-md px-2.5 text-[13px] font-medium transition-colors",
                      isActive
                        ? "bg-accent/10 text-ink before:absolute before:inset-y-2 before:-left-3 before:w-[3px] before:rounded-r before:bg-accent"
                        : "text-ink-2 hover:bg-raised hover:text-ink",
                    )
                  }
                >
                  {({ isActive }) => (
                    <>
                      <item.icon
                        className={clsx("size-4 shrink-0", isActive ? "text-accent" : "text-ink-3 group-hover:text-ink-2")}
                        aria-hidden
                      />
                      <span className="flex-1 truncate">{item.label}</span>
                      {item.badge === "risk" && high + medium > 0 && (
                        <span
                          className={clsx(
                            "num rounded-full px-1.5 text-[10px] leading-4 font-semibold",
                            high > 0 ? "bg-critical/20 text-critical-ink" : "bg-warn/15 text-warn",
                          )}
                          title={`Last 24 h: ${high} high, ${medium} medium risk`}
                        >
                          <span aria-hidden>{high > 0 ? high : medium}</span>
                          <span className="sr-only">{`, ${high} high and ${medium} medium risk in 24 h`}</span>
                        </span>
                      )}
                      {item.badge === "health" && (
                        <span
                          className={clsx(
                            "size-2 rounded-full",
                            TONE_DOT[statusSpec(healthStatus).tone],
                          )}
                          title={`Platform: ${statusSpec(healthStatus).label}`}
                        >
                          <span className="sr-only">{`, platform ${statusSpec(healthStatus).label.toLowerCase()}`}</span>
                        </span>
                      )}
                    </>
                  )}
                </NavLink>
              </li>
            ))}
          </ul>
        </div>
      ))}
      <div className="mt-auto rounded-lg border border-line bg-surface p-3 text-[11px] leading-relaxed text-ink-3">
        <div className="mb-1 font-semibold text-ink-2">Private · one owner</div>
        Your Binance Spot account mirrored read-only into the ledger. Only you can sign in, from this computer.
      </div>
    </nav>
  );
}
