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
  | "COMBINED_PAYMENT_AND_RETURN"
  | "SALES_ORDER";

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

export interface QuickLoginUsersResponse {
  enabled: boolean;
  count: number;
  users: UserPublicProfile[];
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
  advance_credit?: string;
  uninvoiced_orders_total?: string;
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
  advance_credit?: string;
  uninvoiced_orders_total?: string;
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

export interface ERPProduct {
  id: number;
  sku: string | null;
  name: string;
  unit_price: string;
  uom: string;
  qty_available: string;
  currency: string;
}

export interface ProductListResponse {
  integration_mode: string;
  count: number;
  products: ERPProduct[];
}

export interface SalesOrderItem {
  product_id: number;
  sku: string | null;
  product_name: string;
  quantity: string;
  uom: string;
  unit_price: string;
  subtotal: string;
  available_qty: string | null;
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
  order_items?: SalesOrderItem[];
  order_total?: string;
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
  exception_type?: string;
  proposed_amendment?: {
    current_cash_received: string;
    current_return_amount: string;
    current_return_type: string;
    current_erp_transaction_id: string;
    proposed_cash_received: string;
    proposed_return_amount: string;
    proposed_return_type: string;
    proposed_notes?: string | null;
  } | null;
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

export type SessionState =
  | "IDLE"
  | "LISTENING"
  | "PROCESSING"
  | "RETRIEVING_LEDGER"
  | "VALIDATING_POLICY"
  | "AWAITING_CONFIRMATION"
  | "AWAITING_MANAGER_APPROVAL"
  | "COMMITTING"
  | "COMPLETED"
  | "FAILED"
  | "NEEDS_CLARIFICATION";

export type VADProfileName = "quiet" | "field_noisy" | "high_traffic";

export interface VADProfileInfo {
  name: VADProfileName;
  description: string;
  start_sensitivity: string;
  end_sensitivity: string;
  prefix_padding_ms: number;
  silence_duration_ms: number;
}

export interface LiveVoiceConfig {
  provider: string;
  auth_mode: string;
  live_model: string;
  voice_name: string;
  input_audio_format: {
    encoding: string;
    sample_rate: number;
    channels: number;
    mime_type: string;
  };
  output_audio_format: {
    encoding: string;
    sample_rate: number;
    channels: number;
    mime_type: string;
  };
  default_vad_profile: VADProfileName;
  vad_profiles: Record<VADProfileName, VADProfileInfo>;
  ws_path_template: string;
}

export interface AgentSession {
  id: string;
  user_id: string;
  retailer_id: string | null;
  current_transaction_id: string | null;
  channel: string;
  session_status: SessionState;
  context_metadata: Record<string, unknown>;
  created_at: string;
  updated_at: string;
  closed_at: string | null;
}

export interface AudioQualityFrame {
  rms_dbfs: number;
  noise_floor_dbfs: number;
  estimated_snr_db: number;
  environment_level: "QUIET" | "MODERATE_SHOP" | "HIGH_TRAFFIC_NOISE";
  speech_detected: boolean;
  clipping: boolean;
  low_snr_warning: boolean;
  vad_profile: VADProfileName;
}

export interface LiveUsageTelemetry {
  model_identifier: string;
  audio_input_seconds: number;
  audio_output_seconds: number;
  input_tokens: number;
  output_tokens: number;
  total_tokens: number;
  retry_count: number;
  interruption_count: number;
  tool_call_count: number;
  turns_completed: number;
  measurement_type: string;
}

export interface VoiceBenchmarkScenarioResult {
  scenario_id: string;
  title: string;
  language: string;
  target_snr_db: number;
  measured_snr_db: number;
  passed: boolean;
  latency_seconds: number;
  input_transcript?: string;
  agent_transcript?: string;
  usage?: LiveUsageTelemetry;
}

export interface VoiceBenchmarkReport {
  status: "completed" | "not_run";
  executed_at?: string;
  model?: string;
  vad_profile?: string;
  erp_integration_mode?: string;
  total_scenarios?: number;
  passed_count?: number;
  pass_rate_pct?: number;
  results?: VoiceBenchmarkScenarioResult[];
  message?: string;
}

// -------------------------------------------- F13 HITL, Admin, Audit & Economics
export interface ApprovalDetailResponse {
  exception: HITLException;
  transaction: TransactionRecord | null;
  representative: {
    id: string;
    name: string;
    email: string;
    role: string;
    assigned_distributor: string;
  } | null;
  ledger: ERPLedgerSnapshot | null;
}

export interface ApprovalDecisionResponse {
  exception: HITLException;
  transaction: TransactionRecord;
  erp_result: ERPPostingResult | null;
}

export interface PolicyRule {
  id: string;
  policy_name: string;
  policy_type:
    | "CREDIT_LIMIT"
    | "RETURN_CAP"
    | "TRANSACTION_TYPE_RESTRICTION"
    | "APPROVAL_THRESHOLD"
    | "RETAILER_STATUS";
  applicable_role: UserRole | null;
  retailer_scope: string;
  configured_limit: string;
  approval_requirement: "NONE" | "MANAGER_APPROVAL" | "BLOCK";
  source: string;
  active_status: boolean;
  created_at: string;
  updated_at: string;
}

export interface OdooSeedPolicySummary {
  retailer_id: string;
  retailer_name: string;
  credit_limit: string;
  outstanding_balance: string;
  account_status: string;
  source: string;
}

export interface AdminUserListResponse {
  distributor: string;
  count: number;
  users: UserPublicProfile[];
}

export interface AdminPolicyListResponse {
  count: number;
  policies: PolicyRule[];
  odoo_seed_policies: OdooSeedPolicySummary[];
}

export interface CostAssumptions {
  distributor_id: string;
  ai_pricing_source: string;
  ai_text_input_rate_per_1m_usd: string;
  ai_audio_input_rate_per_1m_usd: string;
  ai_text_output_rate_per_1m_usd: string;
  ai_audio_output_rate_per_1m_usd: string;
  ai_audio_tokens_per_second: number;
  cloud_run_cost_per_txn_usd: string;
  firestore_ops_cost_per_txn_usd: string;
  bigquery_ops_cost_per_txn_usd: string;
  erp_api_overhead_per_txn_usd: string;
  retry_infra_overhead_multiplier: string;
  manager_hourly_wage_usd: string;
  hitl_review_minutes_per_exception: string;
  failed_recovery_minutes: string;
  manual_processing_minutes_per_txn: string;
  automated_processing_minutes_per_txn: string;
  manual_staff_hourly_wage_usd: string;
  monthly_fixed_operating_cost_usd: string;
  working_days_per_month: number;
  usd_to_inr_rate: string;
  updated_by: string | null;
  updated_at: string;
}

export interface AuditEventRecord {
  id: string;
  actor_type: string;
  actor_id: string;
  session_id: string | null;
  transaction_id: string | null;
  retailer_id: string | null;
  event_type: string;
  tool_name: string | null;
  request_metadata: Record<string, unknown>;
  response_metadata: Record<string, unknown>;
  result_status: string;
  previous_hash: string | null;
  event_hash: string | null;
  timestamp: string;
}

export interface AuditEventsResponse {
  count: number;
  events: AuditEventRecord[];
}

export interface AuditVerifyResponse {
  checked_count: number;
  total_events: number;
  intact: boolean;
  broken_event_ids: string[];
}

export interface AnalyticsOverviewResponse {
  distributor_id: string;
  persistence_mode: string;
  total_transactions: number;
  completed_transactions: number;
  transactions_metered: number;
  status_breakdown: Record<string, number>;
  total_cash_collected_inr: string;
  total_returns_inr: string;
  hitl_exception_count: number;
  straight_through_rate_pct: number;
  hitl_escalation_rate_pct: number;
  costs_usd: {
    total_measured_ai_cost_usd: string;
    total_estimated_ai_cost_usd: string;
    total_infrastructure_cost_usd: string;
    total_human_handling_cost_usd: string;
    total_automated_cost_usd: string;
    avg_cost_per_metered_txn_usd: string;
    avg_cost_per_metered_txn_inr: string;
    estimated_manual_baseline_usd: string;
    estimated_net_savings_usd: string;
    estimated_net_savings_inr: string;
  };
  generated_at: string;
}

export interface AnalyticsTransactionRow {
  transaction_id: string;
  retailer_id: string;
  transaction_type: string;
  transaction_status: string;
  cash_received_inr: string;
  return_amount_inr: string;
  external_erp_transaction_id: string | null;
  metered: boolean;
  measurement_type: string | null;
  ai_model_identifier?: string;
  audio_input_seconds?: number;
  audio_output_seconds?: number;
  input_tokens?: number;
  output_tokens?: number;
  measured_ai_cost_usd?: string;
  estimated_ai_cost_usd?: string;
  infrastructure_cost_usd?: string;
  human_handling_cost_usd?: string;
  total_estimated_cost_usd?: string;
  total_estimated_cost_inr?: string;
  manual_baseline_cost_usd?: string;
  net_savings_usd?: string;
  created_at: string;
}

export interface AnalyticsTransactionsResponse {
  distributor_id: string;
  count: number;
  metered_count: number;
  daily_trend: {
    date: string;
    transactions: number;
    completed: number;
    cash_collected_inr: string;
    total_cost_usd: string;
    estimated_savings_usd: string;
  }[];
  transactions: AnalyticsTransactionRow[];
}

export interface AnalyticsAgentUsageResponse {
  distributor_id: string;
  measurement_type: string;
  total_sessions: number;
  metered_ai_transactions: number;
  total_audio_input_seconds: number;
  total_audio_output_seconds: number;
  total_input_tokens: number;
  total_output_tokens: number;
  total_tokens: number;
  total_retries: number;
  total_barge_in_interruptions: number;
  total_tool_calls: number;
  total_measured_ai_cost_usd: string;
  avg_tokens_per_metered_txn: number;
  avg_audio_seconds_per_metered_txn: number;
  by_model: {
    model_identifier: string;
    records: number;
    audio_input_seconds: number;
    audio_output_seconds: number;
    input_tokens: number;
    output_tokens: number;
    retry_count: number;
    measured_ai_cost_usd: string;
  }[];
}

export interface VolumeProjectionRow {
  daily_transactions: number;
  monthly_transactions: number;
  monthly_ai_cost_usd: string;
  monthly_infra_cost_usd: string;
  monthly_human_hitl_cost_usd: string;
  monthly_fixed_cost_usd: string;
  total_monthly_operating_cost_usd: string;
  total_monthly_operating_cost_inr: string;
  monthly_manual_baseline_cost_usd: string;
  monthly_gross_savings_usd: string;
  daily_net_benefit_usd: string;
  monthly_net_benefit_usd: string;
  monthly_net_benefit_inr: string;
  roi_pct: number;
  measurement_type: string;
}

export interface UnitEconomicsResponse {
  distributor_id: string;
  persistence_mode: string;
  data_basis: "OBSERVED_BIGQUERY_RECORDS" | "MODEL_ASSUMPTIONS_ONLY";
  transactions_metered: number;
  observed_totals: {
    measurement_type: string;
    total_measured_ai_cost_usd: string;
    total_estimated_ai_cost_usd: string;
    total_infrastructure_cost_usd: string;
    total_human_handling_cost_usd: string;
    total_automated_cost_usd: string;
    total_automated_cost_inr: string;
  };
  per_transaction_economics: {
    ai_cost_usd: string;
    ai_cost_measurement_type: string;
    infrastructure_cost_usd: string;
    infrastructure_cost_measurement_type: string;
    human_handling_cost_usd: string;
    human_handling_cost_measurement_type: string;
    total_automated_cost_usd: string;
    total_automated_cost_inr: string;
    manual_processing_minutes: string;
    automated_processing_minutes: string;
    time_saved_minutes_per_txn: string;
    manual_cost_per_txn_usd: string;
    manual_cost_per_txn_inr: string;
    manual_cost_measurement_type: string;
    savings_per_txn_usd: string;
    savings_per_txn_inr: string;
    cost_reduction_pct: number;
    breakeven_monthly_transactions: number | null;
  };
  volume_projections: VolumeProjectionRow[];
  assumptions: CostAssumptions;
  transparency_disclosures: string[];
  generated_at: string;
}

export interface CloudTelemetryResponse {
  distributor_id: string;
  persistence_mode: string;
  google_cloud_project: string;
  pricing_mode: string;
  live_pricing_catalog?: {
    source: string;
    fetched_at: string;
    bigquery_region: string;
    vertex_ai_rates_per_1m_usd: {
      text_input: string;
      audio_input: string;
      text_output: string;
      audio_output: string;
    };
    bigquery_analysis_usd_per_tib: string;
    skus: Record<string, { sku_id: string; description: string; rate_usd_per_1m_tokens?: string; rate_usd_per_tib?: string; service_id: string }>;
    error: string | null;
  };
  vertex_ai_live: {
    status: string;
    measurement_type: string;
    model: string;
    location: string;
    total_sessions: number;
    sessions_with_telemetry: number;
    total_audio_input_seconds: number;
    total_audio_output_seconds: number;
    total_audio_minutes: number;
    total_input_tokens: number;
    total_output_tokens: number;
    total_tokens: number;
    total_turns_completed: number;
    total_tool_calls: number;
    total_barge_in_interruptions: number;
    total_retries: number;
    total_measured_cost_usd: string;
    total_measured_cost_inr: string;
    applied_rates_per_1m_usd: {
      text_input: string;
      audio_input: string;
      text_output: string;
      audio_output: string;
    };
  };
  bigquery_live: {
    status: string;
    measurement_type: string;
    project: string;
    dataset: string;
    location?: string;
    recent_jobs_sampled: number;
    query_jobs_count?: number;
    total_bytes_processed: number;
    total_bytes_billed: number;
    total_mb_billed: number;
    estimated_query_cost_usd: string;
    pricing_note: string;
  };
  firestore_operational: {
    database: string;
    users_count: number;
    sessions_count: number;
    transactions_count: number;
    policies_count: number;
  };
  generated_at: string;
}


