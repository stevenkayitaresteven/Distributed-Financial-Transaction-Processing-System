/**
 * Response and request shapes of the API gateway, mirroring the services'
 * OpenAPI schemas. Money is always an integer in the currency's minor unit.
 */

export type UUID = string;
export type ISODateTime = string;
export type Currency = "KRW" | "JPY" | "USD" | "EUR";
/** A ledger unit: an ISO currency, or an asset mirrored from an exchange (BTC, USDT...). */
export type Unit = Currency | (string & {});

// ---------------------------------------------------------------- accounts
export type AccountStatus = "ACTIVE" | "FROZEN" | "CLOSED";

export interface Account {
  id: UUID;
  owner_name: string;
  currency: Currency;
  status: AccountStatus;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface AccountPage {
  items: Account[];
  total: number;
  limit: number;
  offset: number;
}

// ---------------------------------------------------------------- payments
export type PaymentKind = "TRANSFER" | "DEPOSIT";
export type PaymentStatus = "PENDING" | "COMPLETED" | "DECLINED";
export type DeclineReason = "INSUFFICIENT_FUNDS" | "ACCOUNT_NOT_ACTIVE" | "CURRENCY_MISMATCH";

export interface Payment {
  id: UUID;
  kind: PaymentKind;
  status: PaymentStatus;
  source_account_id: UUID | null;
  destination_account_id: UUID;
  amount: number;
  currency: Currency;
  description: string | null;
  decline_reason: DeclineReason | null;
  decline_detail: string | null;
  ledger_transaction_id: UUID | null;
  created_at: ISODateTime;
  updated_at: ISODateTime;
}

export interface StatusChange {
  from_status: PaymentStatus | null;
  to_status: PaymentStatus;
  reason: string | null;
  occurred_at: ISODateTime;
}

export interface PaymentDetail extends Payment {
  history: StatusChange[];
}

export interface PaymentPage {
  items: Payment[];
  limit: number;
  offset: number;
}

export interface TransferCreate {
  source_account_id: UUID;
  destination_account_id: UUID;
  amount: number;
  currency: Currency;
  description?: string | null;
}

export interface DepositCreate {
  account_id: UUID;
  amount: number;
  currency: Currency;
  description?: string | null;
}

export type StatsBucket = "minute" | "hour" | "day" | "month";

export interface StatusTotal {
  status: PaymentStatus;
  kind: PaymentKind;
  currency: Currency;
  payments: number;
  amount: number;
}

export interface SeriesPoint {
  bucket_start: ISODateTime;
  payments: number;
  completed: number;
  declined: number;
  pending: number;
  transfers: number;
  deposits: number;
  completed_amount: Partial<Record<Currency, number>>;
  latency_p50_ms: number | null;
  latency_p95_ms: number | null;
}

export interface LatencySummary {
  samples: number;
  p50_ms: number | null;
  p95_ms: number | null;
  p99_ms: number | null;
  max_ms: number | null;
}

export interface PaymentStats {
  generated_at: ISODateTime;
  window_start: ISODateTime;
  window_end: ISODateTime;
  bucket: StatsBucket;
  totals: StatusTotal[];
  window_totals: StatusTotal[];
  series: SeriesPoint[];
  latency: LatencySummary;
  decline_reasons: { reason: string; payments: number }[];
  top_accounts: { account_id: UUID; currency: Currency; payments: number; amount: number }[];
  amount_histogram: { currency: Currency; magnitude: number; payments: number }[];
}

// ---------------------------------------------------------------- ledger
/** EXTERNAL mirrors a balance held outside DFTPS (an exchange wallet). */
export type LedgerAccountKind = "CUSTOMER" | "SYSTEM" | "EXTERNAL";
/** Payments post TRANSFER / DEPOSIT; the exchange mirror posts the EXCHANGE_* kinds. */
export type TransactionKind =
  | PaymentKind
  | "EXCHANGE_OPENING"
  | "EXCHANGE_DEPOSIT"
  | "EXCHANGE_WITHDRAWAL"
  | "EXCHANGE_TRADE"
  | "EXCHANGE_FEE";
export type Direction = "DEBIT" | "CREDIT";
export type TransactionStatus = "POSTED" | "REJECTED";

export interface Balance {
  account_id: UUID;
  kind: LedgerAccountKind;
  currency: Unit;
  /** Set for system and exchange accounts: "Binance testnet · wallet · BTC". */
  label: string | null;
  balance: number;
  last_posting_id: number | null;
  as_of: ISODateTime | null;
}

export interface CurrencyHoldings {
  currency: Unit;
  customer_balance: number;
  customer_accounts: number;
  external_funding: number;
  /** Mirrored exchange wallets in this unit. */
  exchange_balance: number;
  exchange_accounts: number;
}

export interface BalancePage {
  items: Balance[];
  totals: CurrencyHoldings[];
  total: number;
  limit: number;
  offset: number;
}

export interface Posting {
  id: number;
  transaction_id: UUID;
  account_id: UUID;
  direction: Direction;
  amount: number;
  balance_after: number;
  created_at: ISODateTime;
}

export interface StatementLine extends Posting {
  /** Null for exchange activity, which has a reference instead. */
  payment_id: UUID | null;
  reference: string | null;
  kind: TransactionKind;
  description: string | null;
  occurred_at: ISODateTime | null;
}

export interface Statement {
  account_id: UUID;
  currency: Unit;
  items: StatementLine[];
  limit: number;
  offset: number;
}

export interface LedgerTransaction {
  id: UUID;
  /** Exactly one of payment_id (a payment) and reference (exchange activity) is set. */
  payment_id: UUID | null;
  reference: string | null;
  kind: TransactionKind;
  status: TransactionStatus;
  amount: number;
  currency: Unit;
  reject_reason: DeclineReason | null;
  reject_detail: string | null;
  description: string | null;
  occurred_at: ISODateTime | null;
  created_at: ISODateTime;
  postings: Posting[];
}

export interface TransactionPage {
  items: LedgerTransaction[];
  total: number;
  limit: number;
  offset: number;
}

export interface LedgerSummaryRow {
  currency: Unit;
  kind: TransactionKind;
  status: TransactionStatus;
  transactions: number;
  amount: number;
}

export interface CurrencyTotals {
  currency: Unit;
  total_debits: number;
  total_credits: number;
  postings: number;
  balanced: boolean;
}

export interface TrialBalance {
  balanced: boolean;
  currencies: CurrencyTotals[];
  accounts_checked: number;
  mismatches: { account_id: UUID; recorded_balance: number; computed_balance: number }[];
}

// ---------------------------------------------------------------- risk
export type RiskLevel = "LOW" | "MEDIUM" | "HIGH";

export interface RuleHit {
  code: string;
  weight: number;
  detail: string;
}

export interface Assessment {
  payment_id: UUID;
  kind: PaymentKind;
  actor_account_id: UUID;
  counterparty_account_id: UUID | null;
  amount: number;
  currency: Currency;
  score: number;
  level: RiskLevel;
  rules: RuleHit[];
  features: Record<string, unknown>;
  recommendation: string;
  model_version: string;
  shadow_mode: boolean;
  payment_created_at: ISODateTime;
  assessed_at: ISODateTime;
  outcome: { status: string; reason: string | null; decided_at: ISODateTime } | null;
}

export interface AssessmentPage {
  items: Assessment[];
  total: number;
  limit: number;
  offset: number;
}

export interface RiskRule {
  code: string;
  weight: number;
  applies_to: PaymentKind[];
  description: string;
}

export interface RiskSummary {
  window_start: ISODateTime;
  assessed: number;
  by_level: Partial<Record<RiskLevel, number>>;
  score_histogram: { lower: number; assessments: number }[];
  rule_hits: { code: string; hits: number }[];
  outcomes: { level: RiskLevel; status: string; assessments: number }[];
  model: {
    version: string;
    kind: string;
    shadow_mode: boolean;
    high_threshold: number;
    medium_threshold: number;
  };
}

// ---------------------------------------------------------------- notifications
export type NotificationKind =
  | "PAYMENT_SENT"
  | "PAYMENT_RECEIVED"
  | "DEPOSIT_RECEIVED"
  | "PAYMENT_DECLINED";

export interface Notification {
  id: UUID;
  event_id: UUID;
  payment_id: UUID;
  account_id: UUID;
  kind: NotificationKind;
  amount: number;
  currency: Currency;
  balance_after: number | null;
  message: string;
  created_at: ISODateTime;
}

export interface NotificationPage {
  items: Notification[];
  limit: number;
  offset: number;
}

// ---------------------------------------------------------------- events
export type StreamName =
  | "accounts"
  | "payments"
  | "risk"
  | "ledger"
  | "notifications"
  | "exchange"
  | "diagnostics";

export interface StreamEvent {
  id: string; // Redis stream entry ID: "<ms>-<seq>"
  stream: string; // "dfps.payments"
  event_id: UUID;
  event_type: string;
  source: string;
  occurred_at: ISODateTime;
  correlation_id: string | null;
  payload: Record<string, unknown>;
}

export interface EventPage {
  items: StreamEvent[];
  next_before: string | null;
}

export type LiveMessage =
  | { type: "hello"; at: ISODateTime; streams: string[] }
  | { type: "heartbeat"; at: ISODateTime }
  | { type: "event"; at: ISODateTime; event: StreamEvent };

// ---------------------------------------------------------------- system
export type HealthStatus = "ok" | "degraded" | "down";

export interface DependencyHealth {
  status: "ok" | "fail";
  latency_ms: number;
  details?: Record<string, unknown>;
  error?: string | null;
}

export interface ServiceHealth {
  service: string;
  version: string;
  environment: string;
  status: HealthStatus;
  checked_at: ISODateTime;
  dependencies: Record<string, DependencyHealth>;
}

export interface ServiceProbe {
  url: string;
  status: HealthStatus;
  http_status?: number | null;
  latency_ms: number;
  report?: ServiceHealth | null;
  error?: string | null;
}

export interface SystemHealth {
  status: HealthStatus;
  checked_at: ISODateTime;
  gateway: ServiceHealth;
  services: Record<string, ServiceProbe>;
}

export interface MetricsWindow {
  requests: number;
  rps: number;
  server_errors: number;
  client_errors: number;
  error_rate: number;
  p50_ms: number | null;
  p95_ms: number | null;
  p99_ms: number | null;
}

export interface GatewayMetrics {
  scope: string;
  collecting_since: ISODateTime;
  window_seconds: number;
  bucket_seconds: number;
  totals: MetricsWindow;
  series: {
    t: ISODateTime;
    requests: number;
    rps: number;
    server_errors: number;
    client_errors: number;
    p95_ms: number | null;
  }[];
  services: (MetricsWindow & { service: string; internal: boolean })[];
}

export interface ConsumerGroup {
  name: string;
  consumers: number;
  pending: number;
  lag: number | null;
  last_delivered_id: string;
}

export interface StreamInfo {
  stream: string;
  name: string;
  producer: string;
  exists: boolean;
  length: number;
  last_entry_id: string | null;
  last_event_at: ISODateTime | null;
  groups: ConsumerGroup[];
  dead_letter_length: number;
}

export interface StreamsReport {
  checked_at: ISODateTime;
  streams: StreamInfo[];
  totals: { events: number; pending: number; lag: number; dead_letters: number };
}

export interface ComponentAvailability {
  name: string;
  label: string;
  kind: "service" | "infrastructure";
  status: "ok" | "down" | "unknown";
  availability_pct: number | null;
  samples: number;
  latency_ms: number | null;
  p95_latency_ms: number | null;
  last_checked_at: ISODateTime | null;
  error?: string | null;
  dependencies: Record<string, DependencyHealth>;
  history: { t: ISODateTime; up: boolean; latency_ms: number }[];
}

export interface AvailabilityReport {
  interval_seconds: number;
  window_seconds: number;
  collecting_since: ISODateTime;
  components: ComponentAvailability[];
}

// ---------------------------------------------------------------- exchange (Binance mirror)
export type BinanceEnvironment = "off" | "testnet" | "live";
export type ConnectionStatus = "PENDING" | "ACTIVE" | "BLOCKED" | "ERROR" | "RETIRED";
export type OpeningStatus = "NOT_TAKEN" | "QUEUED" | "POSTED" | "EMPTY";
export type ReconciliationStatus = "MATCHED" | "CHECKING" | "MISMATCH";
export type AssetLineStatus = "MATCHED" | "DIFFERENT" | "NOT_MIRRORED";
/** Where an exchange record stands with the ledger. */
export type LedgerStatus = "IN_OPENING" | "WAITING" | "NO_EFFECT" | "QUEUED" | "POSTED" | "UNREPRESENTABLE";
/** Exact decimal amounts arrive as strings ("0.01"), never floats. */
export type Quantity = string;

export interface ExchangeConnection {
  id: UUID;
  venue: string;
  environment: BinanceEnvironment;
  label: string;
  status: ConnectionStatus;
  status_detail: string;
  key_fingerprint: string;
  key_permissions: Record<string, unknown>;
  opening_status: OpeningStatus;
  opening_cutoff: ISODateTime | null;
  opening_taken_at: ISODateTime | null;
  unmirrored_assets: { asset: string; reason: string }[];
  last_sync_at: ISODateTime | null;
  last_history_sync_at: ISODateTime | null;
  created_at: ISODateTime;
}

export interface SyncReport {
  trigger: string;
  /** LOCKED: the signer's key is locked (make binance-unlock); NO_SIGNER: no usable key yet. */
  outcome: "OK" | "PARTIAL" | "BLOCKED" | "RATE_LIMITED" | "ERROR" | "LOCKED" | "NO_SIGNER" | (string & {});
  detail: string;
  new_trades: number;
  new_deposits: number;
  new_withdrawals: number;
  events_queued: number;
  started_at: ISODateTime;
  finished_at: ISODateTime | null;
}

export interface SyncState {
  running: boolean;
  interval_seconds: number;
  next_run_at: ISODateTime | null;
  rate_limited_for_seconds: number;
  used_weight_1m: number | null;
  clock_offset_ms: number;
  last: SyncReport | null;
}

export interface UserStreamState {
  /** WAITING_FOR_KEY: the signer's key is locked or missing; no WebSocket is opened until it is usable. */
  state: "CONNECTING" | "SUBSCRIBED" | "RECONNECTING" | "STOPPED" | "WAITING_FOR_KEY";
  connected_since: ISODateTime | null;
  events_received: number;
  last_event_type: string | null;
  last_event_at: ISODateTime | null;
  last_error: string | null;
}

/** One asset in a reconciliation, in minor units (8 decimals for crypto). */
export interface AssetLine {
  asset: string;
  binance: number;
  ledger: number;
  queued: number;
  in_flight: number;
  difference: number;
  status: AssetLineStatus;
}

export interface ReconciliationRun {
  id: number;
  connection_id: UUID;
  status: ReconciliationStatus;
  assets_checked: number;
  mismatched_assets: string[];
  lines: AssetLine[];
  binance_time: ISODateTime;
  checks: number;
  last_checked_at: ISODateTime;
  created_at: ISODateTime;
}

export interface ExchangeStatus {
  venue: string;
  environment: BinanceEnvironment;
  configured: boolean;
  /** Why the Binance settings in .env were not understood (Binance then stays off). */
  config_error: string | null;
  read_only_enforced: boolean;
  rest_url: string | null;
  symbols: string[];
  unknown_symbols: string[];
  guidance: string;
  notice: string | null;
  connection: ExchangeConnection | null;
  /** The key Binance requests are signed with: never key material. */
  key: ExchangeKey | null;
  sync: SyncState | null;
  user_stream: UserStreamState | null;
  reconciliation: ReconciliationRun | null;
}

/**
 * "signer": sealed in dftps-signer (Rust), which signs DFTPS's read-only requests
 * and nothing else; "env": the HMAC secret in .env (the fallback).
 */
export interface ExchangeKey {
  source: "signer" | "env";
  key_type: "ed25519" | "hmac" | null;
  /** The start of the API key's SHA-256: which key, without showing it. */
  fingerprint: string | null;
  /** Null until the signer has answered. */
  locked: boolean | null;
  environment: BinanceEnvironment | null;
  /** Ed25519: the public key registered on Binance (not a secret). */
  public_key_pem: string | null;
}

// ---------------------------------------------------------------- audit logs (hash chains)
export interface AuditVerification {
  entries: number;
  /** The newest entry's hash: `make audit` keeps it to catch a later rewrite. */
  head: string;
  intact: boolean;
  first_bad_seq: number | null;
  problem: string | null;
}

export interface AuditEntry {
  seq: number;
  at: ISODateTime;
  event: string;
  detail: Record<string, unknown>;
  prev: string;
  hash: string;
}

export interface AuditReport {
  chain: AuditVerification;
  entries: AuditEntry[];
}

export interface SignerAudit {
  available: boolean;
  /** Why the key-use log cannot be shown. */
  reason?: string;
  /** The whole chain, as the signer checked it. */
  chain?: AuditVerification;
  entries?: AuditEntry[];
  /** The entries shown, checked again by the exchange-service against each other. */
  entries_check?: AuditVerification;
}

export interface ExchangeAuditReport {
  exchange: AuditReport;
  signer: SignerAudit;
}

export interface ExchangeBalance {
  asset: string;
  free: Quantity;
  locked: Quantity;
  total: Quantity;
  total_minor: number | null;
  exchange_time: ISODateTime;
  ledger_account_id: UUID;
  reconciliation: AssetLine | null;
}

interface LedgerTracked {
  ledger_status: LedgerStatus;
  reference: string | null;
  movements: { asset: string; amount: number; role: string }[] | null;
  ledger_detail: string | null;
  posted_at: ISODateTime | null;
}

export interface ExchangeTrade extends LedgerTracked {
  id: number;
  symbol: string;
  trade_id: number;
  order_id: number;
  side: "BUY" | "SELL";
  base_asset: string;
  quote_asset: string;
  price: Quantity;
  qty: Quantity;
  quote_qty: Quantity;
  commission: Quantity;
  commission_asset: string;
  is_maker: boolean;
  executed_at: ISODateTime;
}

export interface ExchangeDeposit extends LedgerTracked {
  id: number;
  external_id: string;
  coin: string;
  network: string;
  amount: Quantity;
  status: string;
  status_code: number;
  tx_id: string;
  inserted_at: ISODateTime;
  completed_at: ISODateTime | null;
  in_opening: boolean;
}

export interface ExchangeWithdrawal extends LedgerTracked {
  id: number;
  external_id: string;
  coin: string;
  network: string;
  amount: Quantity;
  fee: Quantity;
  status: string;
  status_code: number;
  tx_id: string;
  applied_at: ISODateTime;
  completed_at: ISODateTime | null;
  in_opening: boolean;
}

export interface SyncRun {
  id: number;
  trigger: string;
  outcome: string;
  detail: string;
  new_trades: number;
  new_deposits: number;
  new_withdrawals: number;
  events_queued: number;
  used_weight_1m: number | null;
  started_at: ISODateTime;
  finished_at: ISODateTime;
}

export interface Page<T> {
  items: T[];
  total: number;
  limit: number;
  offset: number;
}

export interface Accepted {
  status: string;
  detail: string;
}
