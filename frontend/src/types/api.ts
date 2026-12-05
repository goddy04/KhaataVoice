export type UserRole =
  | "FIELD_REPRESENTATIVE"
  | "DELIVERY_REPRESENTATIVE"
  | "SALES_MANAGER"
  | "DISTRIBUTOR_ADMIN"
  | "AUDITOR";

export type AccountStatus = "ACTIVE" | "CREDIT_HOLD" | "RESTRICTED" | "INACTIVE";

export type ReturnType = "none" | "product_return" | "damaged_goods";

export type TransactionType =
  | "CASH_PAYMENT"
  | "PRODUCT_RETURN"
  | "DAMAGED_GOODS_RETURN"
  | "COMBINED_PAYMENT_AND_RETURN";

export type TransactionStatus =
  | "DRAFT"
  | "VALIDATED"
  | "AWAITING_CONFIRMATION"
  | "CONFIRMED"
  | "AWAITING_MANAGER_APPROVAL"
  | "APPROVED"
  | "REJECTED"
  | "COMMITTING"
  | "COMPLETED"
  | "FAILED"
  | "CANCELLED";

export type ApprovalStatus = "PENDING" | "APPROVED" | "REJECTED" | "EXPIRED";

export interface UserPublicProfile {
  id: string;
  name: string;
  email: string;
  role: UserRole;
  status: string;
  assigned_distributor: string;
  assigned_retailer_ids: string[];
  permissions: string[];
  created_at: string;
}

export interface LoginResponse {
  access_token: string;
  token_type: string;
  expires_in: number;
  user: UserPublicProfile;
}

export interface SystemStatusResponse {
  status: string;
  config: {
    app_name: string;
    app_version: string;
    app_env: string;
    persistence_mode: string;
    gemini_provider?: string;
    gemini_live_model?: string;
    google_cloud_project?: string;
  };
  persistence: {
    persistence_mode: string;
    operational: { status: string; engine?: string };
    analytics: { status: string; engine?: string; dataset?: string };
  };
  erp: {
    status: string;
    provider?: string;
    integration_mode: string;
    database?: string;
  };
}

export interface ERPRetailerSummary {
  id: string;
  external_erp_id: string;
  odoo_partner_id: number;
  name: string;
  email: string | null;
  phone: string | null;
  outstanding_balance: string;
  credit_limit: string;
  available_credit: string;
  credit_overage: string;
  account_status: AccountStatus;
  currency: string;
  integration_mode: string;
}

export interface ERPTransactionRecord {
  erp_transaction_id: string;
  erp_document_number: string;
  record_type: string;
  amount: string;
  residual_amount: string;
  currency: string;
  state: string;
  date: string | null;
  reference: string | null;
  partner_id: string;
}

export interface ERPLedgerSnapshot {
  retailer: ERPRetailerSummary;
  outstanding_balance: string;
  credit_limit: string;
  available_credit: string;
  credit_overage: string;
  credit_utilization_pct: number;
  account_status: AccountStatus;
  currency: string;
  seed_policy: {
    use_partner_credit_limit: boolean;
    credit_limit: string;
    trust_level: string;
    source: string;
  };
  recent_invoices: ERPTransactionRecord[];
  recent_payments: ERPTransactionRecord[];
  recent_returns: ERPTransactionRecord[];
  recent_transactions: ERPTransactionRecord[];
  integration_mode: string;
  retrieved_at: string;
}

export interface RetailerListResponse {
  integration_mode: string;
  count: number;
  retailers: ERPRetailerSummary[];
}

export interface TransactionRecord {
  id: string;
  external_erp_transaction_id: string | null;
  retailer_id: string;
  representative_id: string;
  transaction_type: TransactionType;
  cash_received: string;
  return_amount: string;
  return_type: ReturnType;
  currency: string;
  transaction_status: TransactionStatus;
  transaction_version: number;
  confirmation_id: string | null;
  policy_validation_id: string | null;
  idempotency_key: string;
  notes: string | null;
  created_at: string;
  committed_at: string | null;
  updated_at: string;
}

export interface TransactionConfirmation {
  id: string;
  transaction_id: string;
  transaction_version: number;
  confirmation_text: string;
  confirmation_status: "PENDING" | "CONFIRMED" | "INVALIDATED" | "EXPIRED";
  confirmed_by: string;
  confirmed_at: string | null;
  created_at: string;
}

export interface PolicyViolationDetail {
  policy_id: string;
  policy_name: string;
  policy_type: string;
  approval_requirement: string;
  message: string;
}

export interface PolicyValidationResult {
  validation_id: string;
  transaction_id: string;
  transaction_version: number;
  retailer_id: string;
  decision: "ALLOWED" | "REQUIRES_APPROVAL" | "BLOCKED";
  violated_policies: PolicyViolationDetail[];
  current_outstanding_balance: string;
  projected_outstanding_balance: string;
  credit_limit: string;
  remaining_credit: string;
  explanation: string;
  validated_at: string;
}

export interface ERPPostingResult {
  success: boolean;
  erp_transaction_id: string | null;
  erp_document_number: string | null;
  idempotency_key: string;
  duplicate_prevented: boolean;
  status: string;
  integration_mode: string;
  updated_outstanding_balance: string | null;
  message: string;
}

export interface TransactionListResponse {
  count: number;
  transactions: TransactionRecord[];
}

export interface TransactionDetailResponse {
  transaction: TransactionRecord;
  confirmations: TransactionConfirmation[];
}

export interface TransactionUpdateResponse {
  transaction: TransactionRecord;
  invalidated_confirmations: number;
}

export interface TransactionValidationResponse {
  transaction: TransactionRecord;
  validation: PolicyValidationResult;
}

export interface TransactionConfirmResponse {
  transaction: TransactionRecord;
  confirmation: TransactionConfirmation;
}

export interface TransactionCommitResponse {
  transaction: TransactionRecord;
  erp_result: ERPPostingResult;
}

export interface HITLException {
  id: string;
  transaction_id: string;
  policy_id: string;
  retailer_id: string;
  representative_id: string;
  assigned_manager_id: string;
  exception_reason: string;
  approval_status: ApprovalStatus;
  manager_comment: string | null;
  created_at: string;
  approved_at: string | null;
  rejected_at: string | null;
}

export interface ApprovalListResponse {
  count: number;
  approvals: HITLException[];
}

export interface NotificationItem {
  id: string;
  user_id: string;
  notification_type: string;
  title: string;
  message: string;
  transaction_id: string | null;
  exception_id: string | null;
  read: boolean;
  created_at: string;
}

export interface NotificationListResponse {
  count: number;
  unread_count: number;
  notifications: NotificationItem[];
}
