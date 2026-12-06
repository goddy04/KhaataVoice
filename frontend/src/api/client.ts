import type {
  AdminPolicyListResponse,
  AdminUserListResponse,
  AgentSession,
  AnalyticsAgentUsageResponse,
  AnalyticsOverviewResponse,
  AnalyticsTransactionsResponse,
  ApprovalDecisionResponse,
  ApprovalDetailResponse,
  ApprovalListResponse,
  AuditEventsResponse,
  AuditVerifyResponse,
  CloudTelemetryResponse,
  CostAssumptions,
  ERPLedgerSnapshot,
  ERPRetailerSummary,
  HITLException,
  LiveVoiceConfig,
  LoginResponse,
  NotificationItem,
  NotificationListResponse,
  PolicyRule,
  QuickLoginUsersResponse,
  ProductListResponse,
  RetailerListResponse,
  ReturnType,
  SystemStatusResponse,
  TransactionCommitResponse,
  TransactionConfirmResponse,
  TransactionDetailResponse,
  TransactionListResponse,
  TransactionRecord,
  TransactionUpdateResponse,
  TransactionValidationResponse,
  UnitEconomicsResponse,
  UserPublicProfile,
  UserRole,
  VoiceBenchmarkReport,
} from "../types/api";

const API_BASE = (import.meta.env.VITE_API_BASE_URL as string | undefined)?.replace(/\/$/, "") || "";
const TOKEN_KEY = "khaatavoice_access_token";

export class ApiError extends Error {
  status: number;
  code: string;

  constructor(message: string, status: number, code = "API_ERROR") {
    super(message);
    this.name = "ApiError";
    this.status = status;
    this.code = code;
  }
}

export function getStoredToken(): string | null {
  try {
    return localStorage.getItem(TOKEN_KEY);
  } catch {
    return null;
  }
}

export function setStoredToken(token: string | null): void {
  try {
    if (token) {
      localStorage.setItem(TOKEN_KEY, token);
    } else {
      localStorage.removeItem(TOKEN_KEY);
    }
  } catch {
    // Ignore storage restriction errors in sandboxed contexts
  }
}

type UnauthorizedHandler = () => void;
let onUnauthorized: UnauthorizedHandler | null = null;

export function registerUnauthorizedHandler(handler: UnauthorizedHandler | null): void {
  onUnauthorized = handler;
}

export async function apiRequest<T>(
  path: string,
  options: RequestInit & { skipAuth?: boolean } = {}
): Promise<T> {
  const { skipAuth = false, headers: rawHeaders, ...rest } = options;
  const headers = new Headers(rawHeaders);
  if (!headers.has("Content-Type") && rest.body) {
    headers.set("Content-Type", "application/json");
  }
  if (!skipAuth) {
    const token = getStoredToken();
    if (token) {
      headers.set("Authorization", `Bearer ${token}`);
    }
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, { ...rest, headers });
  } catch {
    throw new ApiError(
      "Unable to reach KhaataVoice backend. Ensure FastAPI is running on port 8000.",
      0,
      "NETWORK_ERROR"
    );
  }

  let payload: unknown = null;
  const contentType = response.headers.get("content-type") || "";
  if (contentType.includes("application/json")) {
    try {
      payload = await response.json();
    } catch {
      payload = null;
    }
  }

  if (!response.ok) {
    let message = `Request failed (${response.status})`;
    let code = "HTTP_ERROR";
    if (payload && typeof payload === "object") {
      const obj = payload as Record<string, unknown>;
      if (obj.error && typeof obj.error === "object") {
        const err = obj.error as Record<string, unknown>;
        if (typeof err.message === "string") message = err.message;
        if (typeof err.code === "string") code = err.code;
      } else if (typeof obj.detail === "string") {
        message = obj.detail;
      } else if (Array.isArray(obj.detail) && obj.detail.length > 0) {
        const first = obj.detail[0] as Record<string, unknown>;
        if (typeof first.msg === "string") message = first.msg;
      }
    }
    if (response.status === 401 && !skipAuth && onUnauthorized) {
      onUnauthorized();
    }
    throw new ApiError(message, response.status, code);
  }

  return payload as T;
}

export const api = {
  system: {
    status: () => apiRequest<SystemStatusResponse>("/api/v1/system/status", { skipAuth: true }),
  },
  auth: {
    login: (email: string, password: string) =>
      apiRequest<LoginResponse>("/api/v1/auth/login", {
        method: "POST",
        skipAuth: true,
        body: JSON.stringify({ email, password }),
      }),
    quickLoginUsers: () =>
      apiRequest<QuickLoginUsersResponse>("/api/v1/auth/quick-login-users", { skipAuth: true }),
    quickLogin: (userId: string) =>
      apiRequest<LoginResponse>("/api/v1/auth/quick-login", {
        method: "POST",
        skipAuth: true,
        body: JSON.stringify({ user_id: userId }),
      }),
    me: () => apiRequest<UserPublicProfile>("/api/v1/auth/me"),
    logout: () => apiRequest<{ status: string }>("/api/v1/auth/logout", { method: "POST" }),
  },
  retailers: {
    list: (search?: string) => {
      const qs = search && search.trim() ? `?search=${encodeURIComponent(search.trim())}` : "";
      return apiRequest<RetailerListResponse>(`/api/v1/retailers${qs}`);
    },
    get: (retailerId: string) =>
      apiRequest<ERPRetailerSummary>(`/api/v1/retailers/${encodeURIComponent(retailerId)}`),
    ledger: (retailerId: string) =>
      apiRequest<ERPLedgerSnapshot>(`/api/v1/retailers/${encodeURIComponent(retailerId)}/ledger`),
  },
  products: {
    list: (search?: string, limit = 50) => {
      const sp = new URLSearchParams();
      if (search && search.trim()) sp.set("search", search.trim());
      sp.set("limit", String(limit));
      return apiRequest<ProductListResponse>(`/api/v1/products?${sp.toString()}`);
    },
  },
  transactions: {
    list: (params?: { status?: string; retailer_id?: string; limit?: number }) => {
      const sp = new URLSearchParams();
      if (params?.status) sp.set("status", params.status);
      if (params?.retailer_id) sp.set("retailer_id", params.retailer_id);
      if (params?.limit) sp.set("limit", String(params.limit));
      const qs = sp.toString() ? `?${sp.toString()}` : "";
      return apiRequest<TransactionListResponse>(`/api/v1/transactions${qs}`);
    },
    get: (transactionId: string) =>
      apiRequest<TransactionDetailResponse>(`/api/v1/transactions/${encodeURIComponent(transactionId)}`),
    createDraft: (body: {
      retailer_id: string;
      cash_received?: string;
      return_amount?: string;
      return_type?: ReturnType;
      order_items?: Array<{ product: string | number; quantity: number | string }>;
      notes?: string;
    }) =>
      apiRequest<TransactionRecord>("/api/v1/transactions/draft", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    update: (
      transactionId: string,
      body: {
        cash_received?: string;
        return_amount?: string;
        return_type?: ReturnType;
        notes?: string;
      }
    ) =>
      apiRequest<TransactionUpdateResponse>(`/api/v1/transactions/${encodeURIComponent(transactionId)}`, {
        method: "PATCH",
        body: JSON.stringify(body),
      }),
    validate: (transactionId: string) =>
      apiRequest<TransactionValidationResponse>(
        `/api/v1/transactions/${encodeURIComponent(transactionId)}/validate`,
        { method: "POST" }
      ),
    confirm: (transactionId: string, body: { confirmation_text: string; expected_version: number }) =>
      apiRequest<TransactionConfirmResponse>(
        `/api/v1/transactions/${encodeURIComponent(transactionId)}/confirm`,
        { method: "POST", body: JSON.stringify(body) }
      ),
    commit: (transactionId: string, body: { confirmation_id: string; idempotency_key?: string }) =>
      apiRequest<TransactionCommitResponse>(
        `/api/v1/transactions/${encodeURIComponent(transactionId)}/commit`,
        { method: "POST", body: JSON.stringify(body) }
      ),
  },
  approvals: {
    list: (status?: string) => {
      const qs = status ? `?status=${encodeURIComponent(status)}` : "";
      return apiRequest<ApprovalListResponse>(`/api/v1/approvals${qs}`);
    },
    detail: (exceptionId: string) =>
      apiRequest<ApprovalDetailResponse>(`/api/v1/approvals/${encodeURIComponent(exceptionId)}`),
    escalate: (body: {
      transaction_id: string;
      confirmation_id?: string;
      policy_violation?: string;
      reason?: string;
    }) =>
      apiRequest<HITLException>("/api/v1/approvals/escalate", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    requestAmendment: (body: {
      transaction_id: string;
      proposed_cash_received: string;
      proposed_return_amount: string;
      proposed_return_type: ReturnType;
      reason: string;
      proposed_notes?: string;
    }) =>
      apiRequest<HITLException>("/api/v1/approvals/amendment-request", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    approve: (exceptionId: string, body: { comment: string; auto_commit: boolean }) =>
      apiRequest<ApprovalDecisionResponse>(`/api/v1/approvals/${encodeURIComponent(exceptionId)}/approve`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
    reject: (exceptionId: string, body: { comment: string }) =>
      apiRequest<ApprovalDecisionResponse>(`/api/v1/approvals/${encodeURIComponent(exceptionId)}/reject`, {
        method: "POST",
        body: JSON.stringify(body),
      }),
  },
  audit: {
    events: (params?: {
      actor_id?: string;
      retailer_id?: string;
      transaction_id?: string;
      event_type?: string;
      start_time?: string;
      end_time?: string;
      limit?: number;
    }) => {
      const sp = new URLSearchParams();
      if (params?.actor_id) sp.set("actor_id", params.actor_id);
      if (params?.retailer_id) sp.set("retailer_id", params.retailer_id);
      if (params?.transaction_id) sp.set("transaction_id", params.transaction_id);
      if (params?.event_type) sp.set("event_type", params.event_type);
      if (params?.start_time) sp.set("start_time", params.start_time);
      if (params?.end_time) sp.set("end_time", params.end_time);
      if (params?.limit) sp.set("limit", String(params.limit));
      const qs = sp.toString() ? `?${sp.toString()}` : "";
      return apiRequest<AuditEventsResponse>(`/api/v1/audit/events${qs}`);
    },
    verify: (limit = 200) => apiRequest<AuditVerifyResponse>(`/api/v1/audit/verify?limit=${limit}`),
  },
  admin: {
    listUsers: () => apiRequest<AdminUserListResponse>("/api/v1/admin/users"),
    createUser: (body: {
      name: string;
      email: string;
      password: string;
      role: UserRole;
      assigned_retailer_ids: string[];
    }) =>
      apiRequest<UserPublicProfile>("/api/v1/admin/users", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    updateUser: (
      userId: string,
      body: {
        name?: string;
        role?: UserRole;
        status?: string;
        assigned_retailer_ids?: string[];
      }
    ) =>
      apiRequest<UserPublicProfile>(`/api/v1/admin/users/${encodeURIComponent(userId)}`, {
        method: "PATCH",
        body: JSON.stringify(body),
      }),
    listPolicies: () => apiRequest<AdminPolicyListResponse>("/api/v1/admin/policies"),
    createPolicy: (body: {
      policy_name: string;
      policy_type: PolicyRule["policy_type"];
      retailer_scope: string;
      configured_limit: string;
      approval_requirement: PolicyRule["approval_requirement"];
      active_status: boolean;
    }) =>
      apiRequest<PolicyRule>("/api/v1/admin/policies", {
        method: "POST",
        body: JSON.stringify(body),
      }),
    updatePolicy: (
      policyId: string,
      body: {
        configured_limit?: string;
        approval_requirement?: PolicyRule["approval_requirement"];
        active_status?: boolean;
      }
    ) =>
      apiRequest<PolicyRule>(`/api/v1/admin/policies/${encodeURIComponent(policyId)}`, {
        method: "PATCH",
        body: JSON.stringify(body),
      }),
    getCostAssumptions: () => apiRequest<CostAssumptions>("/api/v1/admin/cost-assumptions"),
    updateCostAssumptions: (body: Partial<CostAssumptions>) =>
      apiRequest<CostAssumptions>("/api/v1/admin/cost-assumptions", {
        method: "PATCH",
        body: JSON.stringify(body),
      }),
    resetCostAssumptions: () =>
      apiRequest<CostAssumptions>("/api/v1/admin/cost-assumptions/reset", {
        method: "POST",
      }),
    health: () => apiRequest<SystemStatusResponse>("/api/v1/admin/health"),
  },
  analytics: {
    overview: () => apiRequest<AnalyticsOverviewResponse>("/api/v1/analytics/overview"),
    transactions: (limit = 100) =>
      apiRequest<AnalyticsTransactionsResponse>(`/api/v1/analytics/transactions?limit=${limit}`),
    agentUsage: () => apiRequest<AnalyticsAgentUsageResponse>("/api/v1/analytics/agent-usage"),
    unitEconomics: (volumes = "100,500,1000,5000") =>
      apiRequest<UnitEconomicsResponse>(
        `/api/v1/analytics/unit-economics?volumes=${encodeURIComponent(volumes)}`
      ),
    cloudTelemetry: (refresh = false) =>
      apiRequest<CloudTelemetryResponse>(
        `/api/v1/analytics/cloud-telemetry${refresh ? "?refresh=true" : ""}`
      ),
  },
  notifications: {
    list: () => apiRequest<NotificationListResponse>("/api/v1/notifications"),
    markRead: (notificationId: string) =>
      apiRequest<NotificationItem>(`/api/v1/notifications/${encodeURIComponent(notificationId)}/read`, {
        method: "POST",
      }),
  },
  agent: {
    liveConfig: () => apiRequest<LiveVoiceConfig>("/api/v1/agent/live/config"),
    createSession: (body?: { retailer_id?: string; channel?: string }) =>
      apiRequest<AgentSession>("/api/v1/agent/sessions", {
        method: "POST",
        body: JSON.stringify({ channel: "web_audio_pwa", ...body }),
      }),
    closeSession: (sessionId: string, reason = "USER_CLOSED") =>
      apiRequest<AgentSession>(`/api/v1/agent/sessions/${encodeURIComponent(sessionId)}/close`, {
        method: "POST",
        body: JSON.stringify({ reason }),
      }),
    voiceBenchmark: () => apiRequest<VoiceBenchmarkReport>("/api/v1/agent/voice/benchmark"),
  },
};

export function buildVoiceWebSocketUrl(sessionId: string, vadProfile: string): string {
  const token = getStoredToken() || "";
  const qs = `token=${encodeURIComponent(token)}&vad_profile=${encodeURIComponent(vadProfile)}`;
  if (API_BASE) {
    const wsBase = API_BASE.replace(/^http/, "ws");
    return `${wsBase}/ws/v1/agent/sessions/${encodeURIComponent(sessionId)}?${qs}`;
  }
  const proto = window.location.protocol === "https:" ? "wss:" : "ws:";
  return `${proto}//${window.location.host}/ws/v1/agent/sessions/${encodeURIComponent(sessionId)}?${qs}`;
}

export function formatINR(amount: string | number | null | undefined): string {
  const num = Number(amount ?? 0);
  if (Number.isNaN(num)) return "₹0.00";
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    minimumFractionDigits: 2,
    maximumFractionDigits: 2,
  }).format(num);
}

export function formatDateTime(iso: string | null | undefined): string {
  if (!iso) return "—";
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return iso;
  return d.toLocaleString("en-IN", {
    day: "2-digit",
    month: "short",
    year: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}
