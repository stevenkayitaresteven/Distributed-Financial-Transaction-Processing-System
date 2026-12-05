/**
 * Response and request shapes of the API gateway, mirroring the services'
 * OpenAPI schemas. Money is always an integer in the currency's minor unit.
 */

export type UUID = string;
export type ISODateTime = string;
export type Currency = "KRW" | "JPY" | "USD" | "EUR";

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
export type LedgerAccountKind = "CUSTOMER" | "SYSTEM";
export type Direction = "DEBIT" | "CREDIT";
export type TransactionStatus = "POSTED" | "REJECTED";

export interface Balance {
  account_id: UUID;
  kind: LedgerAccountKind;
  currency: Currency;
  balance: number;
  last_posting_id: number | null;
  as_of: ISODateTime | null;
}

export interface CurrencyHoldings {
  currency: Currency;
  customer_balance: number;
  customer_accounts: number;
  external_funding: number;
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
  payment_id: UUID;
  kind: PaymentKind;
}

export interface Statement {
  account_id: UUID;
  currency: Currency;
  items: StatementLine[];
  limit: number;
  offset: number;
}

export interface LedgerTransaction {
  id: UUID;
  payment_id: UUID;
  kind: PaymentKind;
  status: TransactionStatus;
  amount: number;
  currency: Currency;
  reject_reason: DeclineReason | null;
  reject_detail: string | null;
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
  currency: Currency;
  kind: PaymentKind;
  status: TransactionStatus;
  transactions: number;
  amount: number;
}

export interface CurrencyTotals {
  currency: Currency;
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
export type StreamName = "accounts" | "payments" | "risk" | "ledger" | "notifications" | "diagnostics";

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
