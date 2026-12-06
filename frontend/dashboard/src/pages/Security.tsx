/**
 * Who signs in to DFTPS and what its Binance key did: the key's state, and the
 * three tamper-evident audit logs (sign-ins, the exchange mirror, key use).
 *
 * Each log is a hash chain: every entry carries the hash of the one before, so
 * an entry changed, removed or reordered breaks the chain from there on. The
 * page shows each chain's check and its newest entries; `make audit` checks
 * every entry of all three and keeps their heads outside the database.
 */
import { KeyRound, Lock, LogIn, Radio, ScrollText, ShieldCheck, TriangleExclamationPoint } from "lucide-react";

import { StatusBadge, StatusDot } from "@/components/ui/Badge";
import { Card, DescriptionList, PageHeader } from "@/components/ui/Card";
import { Segmented } from "@/components/ui/controls";
import { DataTable } from "@/components/ui/DataTable";
import { Banner, EmptyState, ErrorState, LoadingBlock } from "@/components/ui/feedback";
import { StatTile } from "@/components/ui/StatTile";
import { formatDayTime, formatNumber, formatRelative, humanize } from "@/lib/format";
import { useTitle, useUrlState } from "@/lib/hooks";
import { useExchangeAudit, useExchangeStatus, useOwnerAudit } from "@/lib/queries";
import type { AuditEntry, AuditVerification, ExchangeKey } from "@/lib/types";

type LogName = "owner" | "exchange" | "signer";

const LOGS: { value: LogName; label: string }[] = [
  { value: "owner", label: "Sign-ins" },
  { value: "exchange", label: "Exchange" },
  { value: "signer", label: "Key use" },
];

export function SecurityPage() {
  useTitle("Security");
  const exchange = useExchangeStatus();
  const owner = useOwnerAudit();
  const audit = useExchangeAudit();
  const key = exchange.data?.key ?? null;
  const signer = audit.data?.signer;

  return (
    <>
      <PageHeader
        icon={<ShieldCheck className="size-5" />}
        title="Security"
        description="The Binance key, and DFTPS's three audit logs. Each log is a hash chain: changing, removing or reordering any entry shows."
      />
      <KeyBanners keyInfo={key} />
      <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <StatTile
          label="Binance key"
          icon={KeyRound}
          loading={exchange.isPending}
          value={<KeyState keyInfo={key} />}
          context={key ? describeKey(key) : exchange.data ? exchange.data.guidance : "—"}
        />
        <ChainTile label="Sign-in log" icon={LogIn} chain={owner.data?.chain} loading={owner.isPending} error={owner.isError} />
        <ChainTile
          label="Exchange log"
          icon={Radio}
          chain={audit.data?.exchange.chain}
          loading={audit.isPending}
          error={audit.isError}
        />
        <ChainTile
          label="Key-use log (signer)"
          icon={ScrollText}
          chain={signer?.available ? signer.chain : undefined}
          loading={audit.isPending}
          error={audit.isError}
          missing={signer && !signer.available ? signer.reason : undefined}
        />
      </div>
      {key && <KeyCard keyInfo={key} className="mt-4" />}
      <LogsCard className="mt-4" />
    </>
  );
}

function KeyState({ keyInfo }: { keyInfo: ExchangeKey | null }) {
  if (!keyInfo) return <span className="text-ink-3">None</span>;
  if (keyInfo.source === "env") return <StatusDot status="BLOCKED" label="In .env" />;
  if (keyInfo.locked === null) return <span className="text-ink-3">Not answering</span>;
  return <StatusDot status={keyInfo.locked ? "LOCKED" : "UNLOCKED"} />;
}

function describeKey(key: ExchangeKey): string {
  const type = key.key_type === "ed25519" ? "Ed25519" : key.key_type === "hmac" ? "HMAC" : "key";
  const where = key.source === "signer" ? "sealed in the signer" : "secret in .env";
  return `${type} · ${where}${key.fingerprint ? ` · API key ${key.fingerprint}` : " · no API key yet"}`;
}

function KeyBanners({ keyInfo }: { keyInfo: ExchangeKey | null }) {
  if (!keyInfo) return null;
  if (keyInfo.source === "env") {
    return (
      <div className="mb-4">
        <Banner tone="warn" icon={TriangleExclamationPoint} title="The Binance secret is in .env">
          The exchange-service holds it in memory and signs with it. Move it into the signer: make binance-key (a new
          Ed25519 key, recommended) or make binance-key-import, then delete BINANCE_API_SECRET from .env.
        </Banner>
      </div>
    );
  }
  if (keyInfo.locked) {
    return (
      <div className="mb-4">
        <Banner tone="warn" icon={Lock} title="The Binance key is locked: nothing is synced">
          It is after every start of DFTPS. On this computer, in the DFTPS folder: make binance-unlock
        </Banner>
      </div>
    );
  }
  if (!keyInfo.fingerprint) {
    return (
      <div className="mb-4">
        <Banner tone="warn" icon={KeyRound} title="No API key for this key yet">
          Register the public key below on Binance, then: make binance-api-key
        </Banner>
      </div>
    );
  }
  return null;
}

function ChainTile({
  label,
  icon,
  chain,
  loading,
  error,
  missing,
}: {
  label: string;
  icon: typeof KeyRound;
  chain: AuditVerification | undefined;
  loading: boolean;
  error: boolean;
  missing?: string;
}) {
  return (
    <StatTile
      label={label}
      icon={icon}
      loading={loading}
      value={
        chain ? (
          <StatusDot status={chain.intact ? "INTACT" : "CHANGED"} />
        ) : (
          <span className="text-ink-3">{error ? "Unavailable" : "Not kept"}</span>
        )
      }
      context={
        chain
          ? chain.intact
            ? `${formatNumber(chain.entries)} entries · head ${chain.head.slice(0, 12)}`
            : `entry ${chain.first_bad_seq}: ${chain.problem}`
          : missing ?? "—"
      }
    />
  );
}

function KeyCard({ keyInfo, className }: { keyInfo: ExchangeKey; className?: string }) {
  return (
    <Card
      className={className}
      title="Binance key"
      subtitle="Only what may be shown: never the private key or the secret, which stay sealed in the signer."
    >
      <DescriptionList
        columns={3}
        items={[
          {
            label: "Kept",
            value:
              keyInfo.source === "signer"
                ? "dftps-signer: sealed with your passphrase (Argon2id + XChaCha20-Poly1305), no network"
                : ".env (BINANCE_API_SECRET), in the exchange-service's memory",
          },
          {
            label: "Type",
            value:
              keyInfo.key_type === "ed25519"
                ? "Ed25519 (Binance's recommended type)"
                : keyInfo.key_type === "hmac"
                  ? "HMAC-SHA256"
                  : "—",
          },
          { label: "Environment", value: keyInfo.environment ? `Binance ${keyInfo.environment}` : "—" },
          {
            label: "API key",
            value: keyInfo.fingerprint ? <span className="font-mono">{keyInfo.fingerprint}</span> : "none yet (make binance-api-key)",
          },
          {
            label: "State",
            value: <KeyState keyInfo={keyInfo} />,
          },
          {
            label: "May sign",
            value: "DFTPS's read-only requests only: account, trades, deposit and withdrawal history",
          },
          ...(keyInfo.public_key_pem
            ? [
                {
                  label: "Public key (registered on Binance; not a secret)",
                  wide: true,
                  value: (
                    <pre className="w-fit max-w-full overflow-x-auto rounded-md border border-line bg-page px-3 py-2 font-mono text-[11px] text-ink-2">
                      {keyInfo.public_key_pem.trim()}
                    </pre>
                  ),
                },
              ]
            : []),
        ]}
      />
    </Card>
  );
}

function LogsCard({ className }: { className?: string }) {
  const [log, setLog] = useUrlState<LogName>("log", "owner");
  return (
    <Card
      className={className}
      title="Audit logs"
      subtitle="The newest entries, newest first. make audit checks every entry of all three and keeps their heads in .dftps/audit-anchors.jsonl."
      actions={<Segmented label="Audit log" value={log} options={LOGS} onChange={setLog} size="sm" />}
      bodyClassName="p-0"
    >
      {log === "owner" ? <OwnerLog /> : <ExchangeLogs which={log} />}
    </Card>
  );
}

function OwnerLog() {
  const owner = useOwnerAudit();
  if (owner.isPending) return <LoadingBlock rows={6} className="p-4" />;
  if (!owner.data) return <ErrorState error={owner.error} onRetry={() => void owner.refetch()} />;
  return <EntriesTable entries={owner.data.entries} caption="Sign-in log" chain={owner.data.chain} />;
}

function ExchangeLogs({ which }: { which: "exchange" | "signer" }) {
  const audit = useExchangeAudit();
  if (audit.isPending) return <LoadingBlock rows={6} className="p-4" />;
  if (!audit.data) return <ErrorState error={audit.error} onRetry={() => void audit.refetch()} />;
  if (which === "exchange") {
    return <EntriesTable entries={audit.data.exchange.entries} caption="Exchange log" chain={audit.data.exchange.chain} />;
  }
  const signer = audit.data.signer;
  if (!signer.available) {
    return <EmptyState icon={ScrollText} title="No key-use log here">{signer.reason}</EmptyState>;
  }
  const recheck = signer.entries_check;
  return (
    <>
      {recheck && !recheck.intact && (
        <div className="p-4 pb-0">
          <Banner tone="critical" icon={TriangleExclamationPoint} title="These entries do not check out">
            Entry {recheck.first_bad_seq}: {recheck.problem}
          </Banner>
        </div>
      )}
      <EntriesTable entries={signer.entries ?? []} caption="Key-use log" chain={signer.chain} />
    </>
  );
}

function EntriesTable({ entries, caption, chain }: { entries: AuditEntry[]; caption: string; chain?: AuditVerification }) {
  const newestFirst = [...entries].reverse();
  return (
    <>
      {chain && !chain.intact && (
        <div className="p-4 pb-0">
          <Banner tone="critical" icon={TriangleExclamationPoint} title={`${caption} changed at entry ${chain.first_bad_seq}`}>
            {chain.problem}. Nothing in DFTPS changes an entry: someone or something wrote to the log directly.
          </Banner>
        </div>
      )}
      <DataTable
        dense
        caption={caption}
        rows={newestFirst}
        rowKey={(entry) => String(entry.seq)}
        empty={<EmptyState icon={ScrollText} title="Nothing recorded yet" />}
        columns={[
          { key: "seq", header: "#", align: "right", cell: (entry) => <span className="num text-xs text-ink-3">{entry.seq}</span> },
          {
            key: "at",
            header: "When",
            cell: (entry) => (
              <span className="num text-xs text-ink-2" title={entry.at}>
                {formatDayTime(entry.at)} · {formatRelative(entry.at)}
              </span>
            ),
          },
          { key: "event", header: "Event", cell: (entry) => <EventLabel event={entry.event} detail={entry.detail} /> },
          {
            key: "detail",
            header: "Detail",
            hideBelow: "md",
            cell: (entry) => <span className="font-mono text-[11px] break-all text-ink-3">{describeDetail(entry.detail)}</span>,
          },
          {
            key: "hash",
            header: "Hash",
            hideBelow: "lg",
            cell: (entry) => (
              <span className="font-mono text-[11px] text-ink-3" title={`hash ${entry.hash}\nprev ${entry.prev}`}>
                {entry.hash.slice(0, 12)}
              </span>
            ),
          },
        ]}
      />
    </>
  );
}

/** Names that humanize() would get wrong; the rest read fine as they are. */
const EVENT_LABELS: Record<string, string> = {
  api_token_issued: "API token issued",
  sign_in_failed: "Sign-in failed",
  sign_in_refused: "Sign-in refused (paused)",
  signed_out_everywhere: "Signed out everywhere",
  sync_outcome: "Sync outcome",
  key: "Key state",
};

/** Events that say something went wrong, or needs the owner's eye. */
const ALERTS = new Set(["sign_in_failed", "sign_in_refused", "owner_reset", "unlock_failed", "refused"]);

function EventLabel({ event, detail }: { event: string; detail: Record<string, unknown> }) {
  const status = typeof detail.status === "string" ? detail.status : typeof detail.outcome === "string" ? detail.outcome : null;
  return (
    <span className="inline-flex flex-wrap items-center gap-2">
      <span className={ALERTS.has(event) ? "text-[13px] font-medium text-serious" : "text-[13px] text-ink"}>{EVENT_LABELS[event] ?? humanize(event)}</span>
      {status && <StatusBadge status={status} />}
    </span>
  );
}

/** The full entry is in the API (and make audit); a table cell shows the start of long values. */
function clip(text: string, max = 140): string {
  return text.length > max ? `${text.slice(0, max - 1)}…` : text;
}

/** `{"client_ip":"127.0.0.1","reason":"paused"}` -> `client_ip 127.0.0.1 · reason paused` */
function describeDetail(detail: Record<string, unknown>): string {
  const parts = Object.entries(detail)
    .filter(([name, value]) => value !== null && value !== "" && name !== "status" && name !== "outcome")
    .map(([name, value]) => `${name} ${clip(typeof value === "object" ? JSON.stringify(value) : String(value))}`);
  return parts.length ? parts.join(" · ") : "—";
}
