/**
 * Server state. Query keys start with the resource name, which is what the live
 * feed invalidates (see STREAM_QUERY_KEYS), so every page refreshes itself when
 * the event bus says its data changed.
 *
 * `placeholderData: keepPreviousData` holds the previous render while a refetch
 * or a filter change loads: no skeleton flash, no layout jump.
 */
import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";

import { api } from "@/lib/api";
import { useSettings } from "@/lib/settings";
import type {
  AccountStatus,
  Currency,
  DepositCreate,
  LedgerAccountKind,
  LedgerStatus,
  PaymentKind,
  TransactionKind,
  Unit,
  PaymentStatus,
  RiskLevel,
  StatsBucket,
  StreamName,
  TransactionStatus,
  TransferCreate,
  UUID,
} from "@/lib/types";

/** Business data refreshes through the live feed; poll only as a fallback. */
function useFallbackInterval(): number | false {
  const { liveUpdates, refreshSeconds } = useSettings();
  return liveUpdates ? refreshSeconds * 4 * 1000 : refreshSeconds * 1000;
}

const SYSTEM_POLL_MS = 5_000;

// ---------------------------------------------------------------- accounts
export function useAccounts(params: {
  q?: string;
  status?: AccountStatus;
  currency?: Currency;
  limit?: number;
  offset?: number;
}) {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["accounts", "list", params],
    queryFn: ({ signal }) => api.accounts({ ...params, newest_first: true }, signal),
    placeholderData: keepPreviousData,
    refetchInterval,
  });
}

export function useAccount(id: UUID | undefined) {
  return useQuery({
    queryKey: ["accounts", "one", id],
    queryFn: ({ signal }) => api.account(id!, signal),
    enabled: Boolean(id),
  });
}

export function useCreateAccount() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.createAccount,
    onSuccess: () => client.invalidateQueries({ queryKey: ["accounts"] }),
  });
}

export function useSetAccountStatus() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: ({ id, status }: { id: UUID; status: AccountStatus }) =>
      api.setAccountStatus(id, status),
    onSuccess: () => client.invalidateQueries({ queryKey: ["accounts"] }),
  });
}

// ---------------------------------------------------------------- balances
export function useBalances(params: {
  account_id?: UUID[];
  kind?: LedgerAccountKind;
  currency?: Unit;
  limit?: number;
  offset?: number;
}, enabled = true) {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["balances", "list", params],
    queryFn: ({ signal }) => api.balances(params, signal),
    placeholderData: keepPreviousData,
    enabled,
    refetchInterval,
  });
}

export function useBalance(accountId: UUID | undefined) {
  return useQuery({
    queryKey: ["balances", "one", accountId],
    queryFn: ({ signal }) => api.balance(accountId!, signal),
    enabled: Boolean(accountId),
  });
}

export function useStatement(accountId: UUID | undefined, params: { limit?: number; offset?: number }) {
  return useQuery({
    queryKey: ["statement", accountId, params],
    queryFn: ({ signal }) => api.statement(accountId!, params, signal),
    enabled: Boolean(accountId),
    placeholderData: keepPreviousData,
  });
}

// ---------------------------------------------------------------- payments
export function usePayments(params: {
  account_id?: UUID;
  status?: PaymentStatus;
  kind?: PaymentKind;
  limit?: number;
  offset?: number;
}) {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["payments", "list", params],
    queryFn: ({ signal }) => api.payments(params, signal),
    placeholderData: keepPreviousData,
    refetchInterval,
  });
}

export function usePayment(id: UUID | undefined) {
  return useQuery({
    queryKey: ["payment", id],
    queryFn: ({ signal }) => api.payment(id!, signal),
    enabled: Boolean(id),
    // A payment in flight settles within milliseconds; poll briefly in case the feed is off.
    refetchInterval: (query) => (query.state.data?.status === "PENDING" ? 1000 : false),
  });
}

export function usePaymentStats(windowHours: number, bucket: StatsBucket) {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["stats", windowHours, bucket],
    queryFn: ({ signal }) => api.paymentStats({ window_hours: windowHours, bucket }, signal),
    placeholderData: keepPreviousData,
    refetchInterval,
  });
}

function usePaymentMutationInvalidation() {
  const client = useQueryClient();
  return () => {
    for (const key of ["payments", "stats", "balances", "ledger", "risk"]) {
      void client.invalidateQueries({ queryKey: [key] });
    }
  };
}

export function useCreateTransfer() {
  const invalidate = usePaymentMutationInvalidation();
  return useMutation({
    mutationFn: ({ body, idempotencyKey }: { body: TransferCreate; idempotencyKey: string }) =>
      api.createTransfer(body, idempotencyKey),
    onSuccess: invalidate,
  });
}

export function useCreateDeposit() {
  const invalidate = usePaymentMutationInvalidation();
  return useMutation({
    mutationFn: ({ body, idempotencyKey }: { body: DepositCreate; idempotencyKey: string }) =>
      api.createDeposit(body, idempotencyKey),
    onSuccess: invalidate,
  });
}

// ---------------------------------------------------------------- ledger
export function useLedgerTransactions(params: {
  account_id?: UUID;
  payment_id?: UUID;
  status?: TransactionStatus;
  kind?: TransactionKind[];
  limit?: number;
  offset?: number;
}, enabled = true) {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["ledger", "transactions", params],
    queryFn: ({ signal }) => api.ledgerTransactions(params, signal),
    placeholderData: keepPreviousData,
    enabled,
    refetchInterval,
  });
}

export function useLedgerSummary() {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["ledger", "summary"],
    queryFn: ({ signal }) => api.ledgerSummary(signal),
    refetchInterval,
  });
}

export function useTrialBalance() {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["ledger", "trial-balance"],
    queryFn: ({ signal }) => api.trialBalance(signal),
    refetchInterval,
  });
}

// ---------------------------------------------------------------- exchange (Binance mirror)
/**
 * The status card also shows sync timing (next run, user stream state) that no
 * event announces, so it polls briefly on top of the live feed.
 */
export function useExchangeStatus() {
  return useQuery({
    queryKey: ["exchange", "status"],
    queryFn: ({ signal }) => api.exchangeStatus(signal),
    refetchInterval: SYSTEM_POLL_MS,
  });
}

export function useExchangeBalances(includeZero = false) {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["exchange", "balances", includeZero],
    queryFn: ({ signal }) => api.exchangeBalances({ include_zero: includeZero }, signal),
    placeholderData: keepPreviousData,
    refetchInterval,
  });
}

export function useExchangeTrades(params: { symbol?: string; ledger_status?: LedgerStatus; limit?: number; offset?: number }) {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["exchange", "trades", params],
    queryFn: ({ signal }) => api.exchangeTrades(params, signal),
    placeholderData: keepPreviousData,
    refetchInterval,
  });
}

export function useExchangeDeposits(params: { limit?: number; offset?: number }) {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["exchange", "deposits", params],
    queryFn: ({ signal }) => api.exchangeDeposits(params, signal),
    placeholderData: keepPreviousData,
    refetchInterval,
  });
}

export function useExchangeWithdrawals(params: { limit?: number; offset?: number }) {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["exchange", "withdrawals", params],
    queryFn: ({ signal }) => api.exchangeWithdrawals(params, signal),
    placeholderData: keepPreviousData,
    refetchInterval,
  });
}

export function useExchangeReconciliation(params: { limit?: number; offset?: number }) {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["exchange", "reconciliation", params],
    queryFn: ({ signal }) => api.exchangeReconciliation(params, signal),
    placeholderData: keepPreviousData,
    refetchInterval,
  });
}

export function useExchangeSyncRuns(params: { limit?: number; offset?: number }) {
  return useQuery({
    queryKey: ["exchange", "sync-runs", params],
    queryFn: ({ signal }) => api.exchangeSyncRuns(params, signal),
    placeholderData: keepPreviousData,
    refetchInterval: SYSTEM_POLL_MS,
  });
}

// ---------------------------------------------------------------- audit logs
/** No event announces an audit entry: these poll while the Security page is open. */
export function useOwnerAudit(limit = 100) {
  return useQuery({
    queryKey: ["audit", "owner", limit],
    queryFn: ({ signal }) => api.ownerAudit({ limit }, signal),
    placeholderData: keepPreviousData,
    refetchInterval: SYSTEM_POLL_MS,
  });
}

export function useExchangeAudit(limit = 100) {
  return useQuery({
    queryKey: ["audit", "exchange", limit],
    queryFn: ({ signal }) => api.exchangeAudit({ limit }, signal),
    placeholderData: keepPreviousData,
    refetchInterval: SYSTEM_POLL_MS,
  });
}

export function useExchangeSync() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.exchangeSync,
    onSuccess: () => client.invalidateQueries({ queryKey: ["exchange"] }),
  });
}

export function useExchangeRebaseline() {
  const client = useQueryClient();
  return useMutation({
    mutationFn: api.exchangeRebaseline,
    onSuccess: () => {
      for (const key of ["exchange", "ledger", "balances"]) void client.invalidateQueries({ queryKey: [key] });
    },
  });
}

// ---------------------------------------------------------------- risk
export function useRiskAssessments(params: {
  level?: RiskLevel;
  min_score?: number;
  account_id?: UUID;
  limit?: number;
  offset?: number;
}) {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["risk", "assessments", params],
    queryFn: ({ signal }) => api.riskAssessments(params, signal),
    placeholderData: keepPreviousData,
    refetchInterval,
  });
}

export function useRiskAssessment(paymentId: UUID | undefined) {
  return useQuery({
    queryKey: ["risk", "assessment", paymentId],
    queryFn: ({ signal }) => api.riskAssessment(paymentId!, signal),
    enabled: Boolean(paymentId),
    retry: false, // 404 until the risk service has scored it
  });
}

export function useRiskSummary(windowHours: number) {
  const refetchInterval = useFallbackInterval();
  return useQuery({
    queryKey: ["risk", "summary", windowHours],
    queryFn: ({ signal }) => api.riskSummary(windowHours, signal),
    placeholderData: keepPreviousData,
    refetchInterval,
  });
}

export function useRiskRules() {
  return useQuery({
    queryKey: ["risk", "rules"],
    queryFn: ({ signal }) => api.riskRules(signal),
    staleTime: Infinity,
  });
}

// ---------------------------------------------------------------- notifications
export function useNotifications(params: { account_id?: UUID; payment_id?: UUID; limit?: number }) {
  return useQuery({
    queryKey: ["notifications", params],
    queryFn: ({ signal }) => api.notifications(params, signal),
    enabled: Boolean(params.account_id || params.payment_id),
  });
}

// ---------------------------------------------------------------- events
export function useEvents(params: {
  stream?: StreamName[];
  event_type?: string[];
  correlation_id?: string;
  payment_id?: UUID;
  account_id?: UUID;
  before?: string;
  limit?: number;
}, enabled = true) {
  return useQuery({
    queryKey: ["events", params],
    queryFn: ({ signal }) => api.events(params, signal),
    placeholderData: keepPreviousData,
    enabled,
  });
}

// ---------------------------------------------------------------- system
export function useSystemHealth() {
  return useQuery({
    queryKey: ["system", "health"],
    queryFn: ({ signal }) => api.systemHealth(signal),
    refetchInterval: 10_000,
  });
}

export function useGatewayMetrics(windowSeconds: number) {
  return useQuery({
    queryKey: ["system", "metrics", windowSeconds],
    queryFn: ({ signal }) => api.metrics(windowSeconds, signal),
    placeholderData: keepPreviousData,
    refetchInterval: SYSTEM_POLL_MS,
  });
}

export function useStreams() {
  return useQuery({
    queryKey: ["system", "streams"],
    queryFn: ({ signal }) => api.streams(signal),
    refetchInterval: SYSTEM_POLL_MS,
  });
}

export function useAvailability() {
  return useQuery({
    queryKey: ["system", "availability"],
    queryFn: ({ signal }) => api.availability(signal),
    refetchInterval: 10_000,
  });
}
