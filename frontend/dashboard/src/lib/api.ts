/**
 * The dashboard's only way to reach the platform: the API gateway, same origin
 * (Vite's dev proxy or nginx forward /v1 and /health to it).
 */
import type {
  Account,
  AccountPage,
  AccountStatus,
  Assessment,
  AssessmentPage,
  AvailabilityReport,
  Balance,
  BalancePage,
  Currency,
  DepositCreate,
  EventPage,
  Accepted,
  ExchangeBalance,
  ExchangeDeposit,
  AuditReport,
  ExchangeAuditReport,
  ExchangeStatus,
  ExchangeTrade,
  ExchangeWithdrawal,
  LedgerAccountKind,
  LedgerStatus,
  Page,
  ReconciliationRun,
  SyncRun,
  TransactionKind,
  Unit,
  GatewayMetrics,
  LedgerSummaryRow,
  LedgerTransaction,
  NotificationPage,
  Payment,
  PaymentDetail,
  PaymentKind,
  PaymentPage,
  PaymentStats,
  PaymentStatus,
  RiskLevel,
  RiskRule,
  RiskSummary,
  Statement,
  StatsBucket,
  StreamName,
  StreamsReport,
  SystemHealth,
  TransactionPage,
  TransactionStatus,
  TransferCreate,
  TrialBalance,
  UUID,
} from "@/lib/types";

/** An error response from the gateway, with the request ID to quote in a support ticket. */
export class ApiError extends Error {
  readonly status: number;
  readonly detail: unknown;
  readonly requestId: string | null;

  constructor(status: number, detail: unknown, requestId: string | null) {
    super(ApiError.describe(status, detail));
    this.name = "ApiError";
    this.status = status;
    this.detail = detail;
    this.requestId = requestId;
  }

  /** FastAPI returns `detail` as a string, or as a list of validation errors. */
  static describe(status: number, detail: unknown): string {
    if (typeof detail === "string") return detail;
    if (Array.isArray(detail)) {
      return detail
        .map((item: { loc?: unknown[]; msg?: string }) => {
          const field = (item.loc ?? []).filter((part) => part !== "body").join(".");
          return field ? `${field}: ${item.msg}` : (item.msg ?? "invalid input");
        })
        .join("; ");
    }
    if (status === 0) return "Cannot reach the API gateway";
    return `Request failed (HTTP ${status})`;
  }
}

type QueryValue = string | number | boolean | null | undefined | readonly (string | number)[];
export type Query = Record<string, QueryValue>;

/** `?a=1&b=x&b=y`, skipping empty values. Arrays repeat the key, as FastAPI expects. */
export function buildQuery(query: Query = {}): string {
  const params = new URLSearchParams();
  for (const [key, value] of Object.entries(query)) {
    if (value === undefined || value === null || value === "") continue;
    if (Array.isArray(value)) {
      for (const item of value) params.append(key, String(item));
    } else {
      params.append(key, String(value));
    }
  }
  const text = params.toString();
  return text ? `?${text}` : "";
}

interface RequestOptions {
  method?: "GET" | "POST" | "PATCH";
  query?: Query;
  body?: unknown;
  headers?: Record<string, string>;
  signal?: AbortSignal;
}

export async function request<T>(path: string, options: RequestOptions = {}): Promise<T> {
  const { method = "GET", query, body, headers = {}, signal } = options;
  let response: Response;
  try {
    response = await fetch(`${path}${buildQuery(query)}`, {
      method,
      signal,
      headers: {
        Accept: "application/json",
        ...(body === undefined ? {} : { "Content-Type": "application/json" }),
        ...headers,
      },
      body: body === undefined ? undefined : JSON.stringify(body),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "AbortError") throw error;
    throw new ApiError(0, null, null);
  }
  const requestId = response.headers.get("x-request-id");
  const text = await response.text();
  let data: unknown = null;
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = text;
    }
  }
  if (!response.ok) {
    const detail = data && typeof data === "object" && "detail" in data ? data.detail : data;
    throw new ApiError(response.status, detail, requestId);
  }
  return data as T;
}

/** A fresh Idempotency-Key per user intent: retrying the same submit reuses it. */
export function newIdempotencyKey(): string {
  return crypto.randomUUID();
}

export const api = {
  // accounts
  accounts: (
    query: {
      q?: string;
      status?: AccountStatus;
      currency?: Currency;
      newest_first?: boolean;
      limit?: number;
      offset?: number;
    } = {},
    signal?: AbortSignal,
  ) => request<AccountPage>("/v1/accounts", { query, signal }),
  account: (id: UUID, signal?: AbortSignal) => request<Account>(`/v1/accounts/${id}`, { signal }),
  createAccount: (body: { owner_name: string; currency: Currency }) =>
    request<Account>("/v1/accounts", { method: "POST", body }),
  setAccountStatus: (id: UUID, status: AccountStatus) =>
    request<Account>(`/v1/accounts/${id}`, { method: "PATCH", body: { status } }),

  // payments
  payments: (
    query: {
      account_id?: UUID;
      status?: PaymentStatus;
      kind?: PaymentKind;
      limit?: number;
      offset?: number;
    } = {},
    signal?: AbortSignal,
  ) => request<PaymentPage>("/v1/payments", { query, signal }),
  payment: (id: UUID, signal?: AbortSignal) =>
    request<PaymentDetail>(`/v1/payments/${id}`, { signal }),
  paymentStats: (query: { window_hours: number; bucket: StatsBucket }, signal?: AbortSignal) =>
    request<PaymentStats>("/v1/payments/stats", { query, signal }),
  createTransfer: (body: TransferCreate, idempotencyKey: string) =>
    request<Payment>("/v1/transfers", {
      method: "POST",
      body,
      headers: { "Idempotency-Key": idempotencyKey },
    }),
  createDeposit: (body: DepositCreate, idempotencyKey: string) =>
    request<Payment>("/v1/deposits", {
      method: "POST",
      body,
      headers: { "Idempotency-Key": idempotencyKey },
    }),

  // ledger
  balances: (
    query: {
      account_id?: UUID[];
      kind?: LedgerAccountKind;
      currency?: Unit;
      limit?: number;
      offset?: number;
    } = {},
    signal?: AbortSignal,
  ) => request<BalancePage>("/v1/balances", { query, signal }),
  balance: (accountId: UUID, signal?: AbortSignal) =>
    request<Balance>(`/v1/balances/${accountId}`, { signal }),
  statement: (accountId: UUID, query: { limit?: number; offset?: number } = {}, signal?: AbortSignal) =>
    request<Statement>(`/v1/ledger/accounts/${accountId}/postings`, { query, signal }),
  ledgerTransactions: (
    query: {
      account_id?: UUID;
      payment_id?: UUID;
      status?: TransactionStatus;
      kind?: TransactionKind[];
      limit?: number;
      offset?: number;
    } = {},
    signal?: AbortSignal,
  ) => request<TransactionPage>("/v1/ledger/transactions", { query, signal }),
  ledgerTransaction: (id: UUID, signal?: AbortSignal) =>
    request<LedgerTransaction>(`/v1/ledger/transactions/${id}`, { signal }),
  ledgerSummary: (signal?: AbortSignal) =>
    request<{ items: LedgerSummaryRow[] }>("/v1/ledger/summary", { signal }),
  trialBalance: (signal?: AbortSignal) =>
    request<TrialBalance>("/v1/ledger/trial-balance", { signal }),

  // exchange (Binance mirror): read-only, plus "sync now" and "rebaseline"
  exchangeStatus: (signal?: AbortSignal) => request<ExchangeStatus>("/v1/exchange/status", { signal }),
  exchangeBalances: (query: { include_zero?: boolean } = {}, signal?: AbortSignal) =>
    request<ExchangeBalance[]>("/v1/exchange/balances", { query, signal }),
  exchangeTrades: (
    query: { symbol?: string; ledger_status?: LedgerStatus; limit?: number; offset?: number } = {},
    signal?: AbortSignal,
  ) => request<Page<ExchangeTrade>>("/v1/exchange/trades", { query, signal }),
  exchangeDeposits: (query: { limit?: number; offset?: number } = {}, signal?: AbortSignal) =>
    request<Page<ExchangeDeposit>>("/v1/exchange/deposits", { query, signal }),
  exchangeWithdrawals: (query: { limit?: number; offset?: number } = {}, signal?: AbortSignal) =>
    request<Page<ExchangeWithdrawal>>("/v1/exchange/withdrawals", { query, signal }),
  exchangeReconciliation: (query: { limit?: number; offset?: number } = {}, signal?: AbortSignal) =>
    request<Page<ReconciliationRun>>("/v1/exchange/reconciliation", { query, signal }),
  exchangeSyncRuns: (query: { limit?: number; offset?: number } = {}, signal?: AbortSignal) =>
    request<Page<SyncRun>>("/v1/exchange/sync-runs", { query, signal }),
  exchangeSync: () => request<Accepted>("/v1/exchange/sync", { method: "POST" }),
  exchangeAudit: (query: { limit?: number } = {}, signal?: AbortSignal) =>
    request<ExchangeAuditReport>("/v1/exchange/audit", { query, signal }),

  // the owner's sign-in history
  ownerAudit: (query: { limit?: number } = {}, signal?: AbortSignal) =>
    request<AuditReport>("/v1/audit", { query, signal }),
  exchangeRebaseline: () =>
    request<Accepted>("/v1/exchange/rebaseline", { method: "POST", query: { confirm: true } }),

  // risk
  riskAssessments: (
    query: {
      level?: RiskLevel;
      min_score?: number;
      account_id?: UUID;
      limit?: number;
      offset?: number;
    } = {},
    signal?: AbortSignal,
  ) => request<AssessmentPage>("/v1/risk/assessments", { query, signal }),
  riskAssessment: (paymentId: UUID, signal?: AbortSignal) =>
    request<Assessment>(`/v1/risk/assessments/${paymentId}`, { signal }),
  riskRules: (signal?: AbortSignal) => request<RiskRule[]>("/v1/risk/rules", { signal }),
  riskSummary: (windowHours: number, signal?: AbortSignal) =>
    request<RiskSummary>("/v1/risk/summary", { query: { window_hours: windowHours }, signal }),

  // notifications
  notifications: (
    query: { account_id?: UUID; payment_id?: UUID; limit?: number; offset?: number } = {},
    signal?: AbortSignal,
  ) => request<NotificationPage>("/v1/notifications", { query, signal }),

  // events (gateway)
  events: (
    query: {
      stream?: StreamName[];
      event_type?: string[];
      correlation_id?: string;
      payment_id?: UUID;
      account_id?: UUID;
      before?: string;
      limit?: number;
    } = {},
    signal?: AbortSignal,
  ) => request<EventPage>("/v1/events", { query, signal }),

  // system (gateway)
  systemHealth: (signal?: AbortSignal) => systemHealth(signal),
  metrics: (windowSeconds: number, signal?: AbortSignal) =>
    request<GatewayMetrics>("/v1/system/metrics", {
      query: { window_seconds: windowSeconds },
      signal,
    }),
  streams: (signal?: AbortSignal) => request<StreamsReport>("/v1/system/streams", { signal }),
  availability: (signal?: AbortSignal) =>
    request<AvailabilityReport>("/v1/system/availability", { signal }),
};

/** /health/system answers 503 with a full report when something is down: that is data, not an error. */
async function systemHealth(signal?: AbortSignal): Promise<SystemHealth> {
  try {
    return await request<SystemHealth>("/health/system", { signal });
  } catch (error) {
    if (error instanceof ApiError && error.status === 503 && isSystemHealth(error.detail)) {
      return error.detail;
    }
    throw error;
  }
}

function isSystemHealth(value: unknown): value is SystemHealth {
  return Boolean(value && typeof value === "object" && "services" in value && "gateway" in value);
}
