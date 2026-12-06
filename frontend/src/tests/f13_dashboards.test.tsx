import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";

function mockJson(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

const SYSTEM_STATUS = {
  status: "healthy",
  config: { app_name: "KhaataVoice", app_version: "0.1.0", app_env: "development", persistence_mode: "GCP_LIVE", gemini_live_model: "gemini-live-2.5-flash-native-audio" },
  persistence: { persistence_mode: "GCP_LIVE", operational: { status: "healthy", engine: "firestore" }, analytics: { status: "healthy", engine: "bigquery" } },
  erp: { status: "healthy", provider: "ODOO", integration_mode: "LIVE_ODOO_ERP", database: "ERP" },
};

const MANAGER_USER = {
  id: "usr_mgr_1",
  name: "Meera Sales Manager",
  email: "manager.test@khaatavoice.in",
  role: "SALES_MANAGER",
  status: "ACTIVE",
  assigned_distributor: "dist_01",
  assigned_retailer_ids: [],
  permissions: [
    "retailer:read:distributor",
    "ledger:read:distributor",
    "transaction:read:distributor",
    "approval:read:assigned",
    "approval:decide",
    "analytics:read:summary",
  ],
  created_at: "2026-12-05T10:00:00Z",
};

const ADMIN_USER = {
  id: "usr_adm_1",
  name: "Arjun Admin",
  email: "admin.test@khaatavoice.in",
  role: "DISTRIBUTOR_ADMIN",
  status: "ACTIVE",
  assigned_distributor: "dist_01",
  assigned_retailer_ids: [],
  permissions: [
    "admin:users:manage",
    "admin:policies:manage",
    "admin:settings:manage",
    "system:health:read",
    "audit:read",
    "analytics:read:summary",
    "analytics:read:full",
    "approval:read:distributor",
  ],
  created_at: "2026-12-05T10:00:00Z",
};

describe("F13 Enterprise Management Dashboards (HITL, Admin, Audit, Unit Economics)", () => {
  it("allows Sales Manager to inspect live Odoo ledger context and approve a pending HITL exception", async () => {
    localStorage.setItem("khaatavoice_access_token", "mgr-jwt");
    let excStatus = "PENDING";
    let managerComment: string | null = null;

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || "GET";
        if (url.endsWith("/api/v1/system/status")) return mockJson(SYSTEM_STATUS);
        if (url.endsWith("/api/v1/auth/me")) return mockJson(MANAGER_USER);
        if (url.endsWith("/api/v1/notifications")) return mockJson({ count: 0, unread_count: 0, notifications: [] });
        if (url.startsWith("/api/v1/approvals?") || url.endsWith("/api/v1/approvals")) {
          return mockJson({
            count: excStatus === "PENDING" ? 1 : 0,
            approvals:
              excStatus === "PENDING"
                ? [
                    {
                      id: "exc_hitl_1",
                      transaction_id: "txn_99",
                      policy_id: "pol_return_cap",
                      retailer_id: "KV-RET-003",
                      representative_id: "usr_rep_1",
                      assigned_manager_id: "usr_mgr_1",
                      exception_reason: "Return amount ₹2,000 exceeds ₹1,500 limit",
                      approval_status: excStatus,
                      manager_comment: managerComment,
                      created_at: "2026-12-05T12:00:00Z",
                      approved_at: null,
                      rejected_at: null,
                    },
                  ]
                : [],
          });
        }
        if (url.endsWith("/api/v1/approvals/exc_hitl_1") && method === "GET") {
          return mockJson({
            exception: {
              id: "exc_hitl_1",
              transaction_id: "txn_99",
              policy_id: "pol_return_cap",
              retailer_id: "KV-RET-003",
              representative_id: "usr_rep_1",
              assigned_manager_id: "usr_mgr_1",
              exception_reason: "Return amount ₹2,000 exceeds ₹1,500 limit",
              approval_status: excStatus,
              manager_comment: managerComment,
              created_at: "2026-12-05T12:00:00Z",
              approved_at: null,
              rejected_at: null,
            },
            transaction: {
              id: "txn_99",
              retailer_id: "KV-RET-003",
              cash_received: "5000.00",
              return_amount: "2000.00",
              return_type: "damaged_goods",
              transaction_status: excStatus === "APPROVED" ? "APPROVED" : "AWAITING_MANAGER_APPROVAL",
              transaction_version: 1,
            },
            representative: { id: "usr_rep_1", name: "Ravi Rep", email: "rep@dist.in", role: "FIELD_REPRESENTATIVE", assigned_distributor: "dist_01" },
            ledger: {
              retailer: { id: "KV-RET-003", name: "Lakshmi Traders" },
              outstanding_balance: "26900.00",
              credit_limit: "25000.00",
              available_credit: "0.00",
              credit_utilization_pct: 107.6,
              account_status: "CREDIT_HOLD",
              integration_mode: "LIVE_ODOO_ERP",
            },
          });
        }
        if (url.endsWith("/api/v1/approvals/exc_hitl_1/approve") && method === "POST") {
          const body = JSON.parse(String(init?.body || "{}"));
          excStatus = "APPROVED";
          managerComment = body.comment;
          return mockJson({
            exception: { id: "exc_hitl_1", approval_status: "APPROVED", manager_comment: body.comment },
            transaction: { id: "txn_99", transaction_status: "APPROVED" },
            erp_result: null,
          });
        }
        return mockJson({});
      })
    );

    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={["/approvals"]}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText(/supporting live odoo ledger: lakshmi traders/i)).toBeInTheDocument();
    await user.type(screen.getByLabelText(/manager decision comment/i), "Verified damaged cartons with depot supervisor");
    await user.click(screen.getByRole("button", { name: /approve exception/i }));

    expect(await screen.findByText(/exception exc_hitl_1 approved/i)).toBeInTheDocument();
  });

  it("renders Admin Console (Policies & Cost Assumptions), Audit SHA-256 Verify, and Unit Economics Dashboard", async () => {
    localStorage.setItem("khaatavoice_access_token", "adm-jwt");

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || "GET";
        if (url.endsWith("/api/v1/system/status") || url.endsWith("/api/v1/admin/health")) {
          return mockJson(SYSTEM_STATUS);
        }
        if (url.endsWith("/api/v1/auth/me")) return mockJson(ADMIN_USER);
        if (url.endsWith("/api/v1/notifications")) return mockJson({ count: 0, unread_count: 0, notifications: [] });
        if (url.endsWith("/api/v1/admin/users")) return mockJson({ distributor: "dist_01", count: 1, users: [ADMIN_USER] });
        if (url.endsWith("/api/v1/admin/policies")) {
          return mockJson({
            count: 1,
            policies: [
              {
                id: "pol_1",
                policy_name: "Return Cap",
                policy_type: "RETURN_CAP",
                applicable_role: null,
                retailer_scope: "ALL",
                configured_limit: "1500.00",
                approval_requirement: "MANAGER_APPROVAL",
                source: "DISTRIBUTOR_ADMIN",
                active_status: true,
                created_at: "2026-12-05T10:00:00Z",
                updated_at: "2026-12-05T10:00:00Z",
              },
            ],
            odoo_seed_policies: [
              { retailer_id: "KV-RET-001", retailer_name: "Kumar Stores", credit_limit: "50000.00", outstanding_balance: "6500.00", account_status: "ACTIVE", source: "ODOO_LIVE" },
            ],
          });
        }
        if (url.endsWith("/api/v1/admin/cost-assumptions") && method === "GET") {
          return mockJson({
            distributor_id: "dist_01",
            ai_pricing_source: "Vertex AI published rates",
            ai_text_input_rate_per_1m_usd: "0.50",
            ai_audio_input_rate_per_1m_usd: "3.00",
            ai_text_output_rate_per_1m_usd: "2.00",
            ai_audio_output_rate_per_1m_usd: "12.00",
            ai_audio_tokens_per_second: 25,
            cloud_run_cost_per_txn_usd: "0.000400",
            firestore_ops_cost_per_txn_usd: "0.000150",
            bigquery_ops_cost_per_txn_usd: "0.000050",
            erp_api_overhead_per_txn_usd: "0.000100",
            retry_infra_overhead_multiplier: "0.15",
            manager_hourly_wage_usd: "6.00",
            hitl_review_minutes_per_exception: "2.00",
            failed_recovery_minutes: "3.00",
            manual_processing_minutes_per_txn: "4.50",
            automated_processing_minutes_per_txn: "0.45",
            manual_staff_hourly_wage_usd: "3.00",
            monthly_fixed_operating_cost_usd: "45.00",
            working_days_per_month: 26,
            usd_to_inr_rate: "84.00",
            updated_by: null,
            updated_at: "2026-12-05T10:00:00Z",
          });
        }
        if (url.startsWith("/api/v1/audit/events")) {
          return mockJson({
            count: 1,
            events: [
              {
                id: "aud_1",
                actor_type: "USER",
                actor_id: "usr_rep_1",
                session_id: "ses_1",
                transaction_id: "txn_1",
                retailer_id: "KV-RET-001",
                event_type: "TRANSACTION_COMMITTED",
                tool_name: "commit_txn",
                request_metadata: { version: 1 },
                response_metadata: { erp_document_number: "PBNK1/26-27/0001" },
                result_status: "SUCCESS",
                previous_hash: "GENESIS",
                event_hash: "abcdef1234567890",
                timestamp: "2026-12-05T12:00:00Z",
              },
            ],
          });
        }
        if (url.startsWith("/api/v1/audit/verify")) {
          return mockJson({ checked_count: 1, total_events: 1, intact: true, broken_event_ids: [] });
        }
        if (url.endsWith("/api/v1/analytics/overview")) {
          return mockJson({
            distributor_id: "dist_01",
            persistence_mode: "GCP_LIVE",
            total_transactions: 10,
            completed_transactions: 9,
            transactions_metered: 9,
            status_breakdown: { COMPLETED: 9 },
            total_cash_collected_inr: "90000.00",
            total_returns_inr: "2000.00",
            hitl_exception_count: 1,
            straight_through_rate_pct: 88.89,
            hitl_escalation_rate_pct: 10.0,
            costs_usd: {
              total_measured_ai_cost_usd: "0.030000",
              total_estimated_ai_cost_usd: "0.000000",
              total_infrastructure_cost_usd: "0.006300",
              total_human_handling_cost_usd: "0.200000",
              total_automated_cost_usd: "0.236300",
              avg_cost_per_metered_txn_usd: "0.026256",
              avg_cost_per_metered_txn_inr: "2.21",
              estimated_manual_baseline_usd: "2.025000",
              estimated_net_savings_usd: "1.788700",
              estimated_net_savings_inr: "150.25",
            },
            generated_at: "2026-12-05T12:00:00Z",
          });
        }
        if (url.startsWith("/api/v1/analytics/transactions")) {
          return mockJson({ distributor_id: "dist_01", count: 0, metered_count: 0, daily_trend: [], transactions: [] });
        }
        if (url.endsWith("/api/v1/analytics/agent-usage")) {
          return mockJson({
            distributor_id: "dist_01",
            measurement_type: "MEASURED",
            total_sessions: 9,
            metered_ai_transactions: 9,
            total_audio_input_seconds: 45.2,
            total_audio_output_seconds: 51.0,
            total_input_tokens: 24000,
            total_output_tokens: 2500,
            total_tokens: 26500,
            total_retries: 0,
            total_barge_in_interruptions: 2,
            total_tool_calls: 36,
            total_measured_ai_cost_usd: "0.030000",
            avg_tokens_per_metered_txn: 2944.4,
            avg_audio_seconds_per_metered_txn: 10.69,
            by_model: [],
          });
        }
        if (url.endsWith("/api/v1/analytics/cloud-telemetry")) {
          return mockJson({
            distributor_id: "dist_01",
            persistence_mode: "GCP_LIVE",
            google_cloud_project: "khaatavoice-prod",
            pricing_mode: "AUTO_BUILT_IN_PUBLISHED_GCP_RATES",
            vertex_ai_live: {
              status: "live",
              measurement_type: "MEASURED",
              model: "gemini-live-2.5-flash-native-audio",
              location: "us-central1",
              total_sessions: 15,
              sessions_with_telemetry: 12,
              total_audio_input_seconds: 1200.0,
              total_audio_output_seconds: 600.0,
              total_audio_minutes: 30.0,
              total_input_tokens: 80000,
              total_output_tokens: 25000,
              total_tokens: 105000,
              total_turns_completed: 120,
              total_tool_calls: 60,
              total_barge_in_interruptions: 10,
              total_retries: 0,
              total_measured_cost_usd: "0.350000",
              total_measured_cost_inr: "29.40",
              applied_rates_per_1m_usd: { text_input: "0.50", audio_input: "3.00", text_output: "2.00", audio_output: "12.00" },
            },
            bigquery_live: {
              status: "live",
              measurement_type: "MEASURED",
              project: "khaatavoice-prod",
              dataset: "khaatavoice_audit",
              recent_jobs_sampled: 42,
              query_jobs_count: 42,
              total_bytes_processed: 10485760,
              total_bytes_billed: 10485760,
              total_mb_billed: 10.0,
              estimated_query_cost_usd: "0.000060",
              pricing_note: "Priced at $6.25/TiB",
            },
            firestore_operational: { database: "(default)", users_count: 4, sessions_count: 15, transactions_count: 10, policies_count: 2 },
            generated_at: "2026-12-06T03:00:00Z",
          });
        }
        if (url.startsWith("/api/v1/analytics/unit-economics")) {
          return mockJson({
            distributor_id: "dist_01",
            persistence_mode: "GCP_LIVE",
            data_basis: "OBSERVED_BIGQUERY_RECORDS",
            transactions_metered: 9,
            observed_totals: {
              measurement_type: "MIXED",
              total_measured_ai_cost_usd: "0.030000",
              total_estimated_ai_cost_usd: "0.000000",
              total_infrastructure_cost_usd: "0.006300",
              total_human_handling_cost_usd: "0.200000",
              total_automated_cost_usd: "0.236300",
              total_automated_cost_inr: "19.85",
            },
            per_transaction_economics: {
              ai_cost_usd: "0.003333",
              ai_cost_measurement_type: "MEASURED",
              infrastructure_cost_usd: "0.000700",
              infrastructure_cost_measurement_type: "ESTIMATED",
              human_handling_cost_usd: "0.022222",
              human_handling_cost_measurement_type: "ESTIMATED",
              total_automated_cost_usd: "0.026256",
              total_automated_cost_inr: "2.21",
              manual_processing_minutes: "4.50",
              automated_processing_minutes: "0.45",
              time_saved_minutes_per_txn: "4.05",
              manual_cost_per_txn_usd: "0.225000",
              manual_cost_per_txn_inr: "18.90",
              manual_cost_measurement_type: "ESTIMATED",
              savings_per_txn_usd: "0.198744",
              savings_per_txn_inr: "16.69",
              cost_reduction_pct: 88.33,
              breakeven_monthly_transactions: 226,
            },
            volume_projections: [
              {
                daily_transactions: 1000,
                monthly_transactions: 26000,
                monthly_ai_cost_usd: "86.66",
                monthly_infra_cost_usd: "18.20",
                monthly_human_hitl_cost_usd: "577.77",
                monthly_fixed_cost_usd: "45.00",
                total_monthly_operating_cost_usd: "727.63",
                total_monthly_operating_cost_inr: "61120.92",
                monthly_manual_baseline_cost_usd: "5850.00",
                monthly_gross_savings_usd: "5167.34",
                daily_net_benefit_usd: "197.01",
                monthly_net_benefit_usd: "5122.34",
                monthly_net_benefit_inr: "430276.56",
                roi_pct: 703.98,
                measurement_type: "ESTIMATED",
              },
            ],
            assumptions: { monthly_fixed_operating_cost_usd: "45.00", working_days_per_month: 26 },
            transparency_disclosures: ["AI tokens are MEASURED; infra & manual baselines are ESTIMATED."],
            generated_at: "2026-12-05T12:00:00Z",
          });
        }
        return mockJson({});
      })
    );

    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={["/audit"]}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>
    );

    // Audit Explorer + SHA-256 chain verify
    expect(await screen.findByText("TRANSACTION_COMMITTED")).toBeInTheDocument();
    await user.click(screen.getByRole("button", { name: /verify sha-256 hash chain/i }));
    expect(await screen.findByText(/hash chain integrity: intact/i)).toBeInTheDocument();

    // Navigate to Unit Economics Dashboard via sidebar
    await user.click(screen.getByRole("link", { name: /unit economics/i }));
    expect(await screen.findByText(/live google cloud usage/i)).toBeInTheDocument();
    expect(screen.getByText(/basis: observed bigquery records/i)).toBeInTheDocument();
    expect(screen.getByText(/88.33% reduction/i)).toBeInTheDocument();
    expect(screen.getByText(/1,000\/day/i)).toBeInTheDocument();

    // Navigate to Admin Console via sidebar & switch to Policies tab
    await user.click(screen.getByRole("link", { name: /admin console/i }));
    await waitFor(() => expect(screen.getByText(/distributor administrator console/i)).toBeInTheDocument());
    await user.click(screen.getByRole("tab", { name: /policies/i }));
    expect(await screen.findByText("Return Cap")).toBeInTheDocument();
    expect(screen.getByText("Kumar Stores")).toBeInTheDocument();
  });
});
