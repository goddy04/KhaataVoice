import { render, screen, waitFor } from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { MemoryRouter } from "react-router-dom";
import { describe, expect, it, vi } from "vitest";
import { AppRoutes } from "../App";
import { AuthProvider } from "../context/AuthContext";

const REP_USER = {
  id: "usr_rep_1",
  name: "Ravi Field Rep",
  email: "rep.test@khaatavoice.in",
  role: "FIELD_REPRESENTATIVE",
  status: "ACTIVE",
  assigned_distributor: "dist_01",
  assigned_retailer_ids: ["KV-RET-001", "KV-RET-003"],
  permissions: [
    "retailer:read:assigned",
    "ledger:read:assigned",
    "transaction:create:draft",
    "transaction:update:own",
    "transaction:validate:own",
    "transaction:confirm:own",
    "transaction:commit:own",
    "transaction:read:own",
    "approval:read:own",
    "agent:session:use",
  ],
  created_at: "2026-12-05T10:00:00Z",
};

const SYSTEM_STATUS = {
  status: "healthy",
  config: { app_name: "KhaataVoice", app_version: "0.1.0", app_env: "development", persistence_mode: "GCP_LIVE" },
  persistence: { persistence_mode: "GCP_LIVE", operational: { status: "healthy" }, analytics: { status: "healthy" } },
  erp: { status: "healthy", provider: "ODOO", integration_mode: "LIVE_ODOO_ERP", database: "ERP" },
};

const SAMPLE_RETAILERS = {
  integration_mode: "LIVE_ODOO_ERP",
  count: 2,
  retailers: [
    {
      id: "KV-RET-001",
      external_erp_id: "6",
      odoo_partner_id: 6,
      name: "Kumar Stores",
      email: null,
      phone: null,
      outstanding_balance: "6500.00",
      credit_limit: "50000.00",
      available_credit: "43500.00",
      credit_overage: "0.00",
      account_status: "ACTIVE",
      currency: "INR",
      integration_mode: "LIVE_ODOO_ERP",
    },
    {
      id: "KV-RET-003",
      external_erp_id: "8",
      odoo_partner_id: 8,
      name: "Lakshmi Traders",
      email: null,
      phone: null,
      outstanding_balance: "26900.00",
      credit_limit: "25000.00",
      available_credit: "0.00",
      credit_overage: "1900.00",
      account_status: "CREDIT_HOLD",
      currency: "INR",
      integration_mode: "LIVE_ODOO_ERP",
    },
  ],
};

function mockJsonResponse(body: unknown, status = 200): Response {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}

describe("F11 Frontend Core Shell, Auth, Retailers & Transaction Review", () => {
  it("defaults to Quick Login role directory and toggles cleanly to email/password auth", async () => {
    const MGR_USER = {
      id: "usr_mgr_1",
      name: "Meera Sales Manager",
      email: "mgr.test@khaatavoice.in",
      role: "SALES_MANAGER",
      status: "ACTIVE",
      assigned_distributor: "dist_01",
      assigned_retailer_ids: [],
      permissions: ["approval:read:distributor", "approval:decide"],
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
      permissions: ["admin:users:manage", "admin:policies:manage"],
      created_at: "2026-12-05T10:00:00Z",
    };

    let failQuickFirst = true;
    const fetchMock = vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
      const url = String(input);
      if (url.endsWith("/api/v1/system/status")) return mockJsonResponse(SYSTEM_STATUS);
      if (url.endsWith("/api/v1/auth/quick-login-users")) {
        return mockJsonResponse({
          enabled: true,
          count: 3,
          users: [REP_USER, MGR_USER, ADMIN_USER],
        });
      }
      if (url.endsWith("/api/v1/auth/quick-login")) {
        const body = JSON.parse(String(init?.body || "{}"));
        if (failQuickFirst) {
          failQuickFirst = false;
          return mockJsonResponse(
            { error: { code: "AUTHORIZATION_ERROR", message: "User account is suspended" } },
            403
          );
        }
        expect(body.user_id).toBe(REP_USER.id);
        return mockJsonResponse({
          access_token: "test-jwt-token",
          token_type: "bearer",
          expires_in: 1800,
          user: REP_USER,
        });
      }
      if (url.endsWith("/api/v1/auth/login")) {
        const body = JSON.parse(String(init?.body || "{}"));
        if (body.password === "wrong") {
          return mockJsonResponse(
            { error: { code: "AUTHENTICATION_ERROR", message: "Invalid email or password" } },
            401
          );
        }
        return mockJsonResponse({
          access_token: "test-jwt-token",
          token_type: "bearer",
          expires_in: 1800,
          user: REP_USER,
        });
      }
      if (url.endsWith("/api/v1/notifications")) {
        return mockJsonResponse({ count: 0, unread_count: 0, notifications: [] });
      }
      if (url.startsWith("/api/v1/retailers")) return mockJsonResponse(SAMPLE_RETAILERS);
      if (url.startsWith("/api/v1/transactions")) return mockJsonResponse({ count: 0, transactions: [] });
      if (url.startsWith("/api/v1/approvals")) return mockJsonResponse({ count: 0, approvals: [] });
      return mockJsonResponse({});
    });
    vi.stubGlobal("fetch", fetchMock);

    const user = userEvent.setup();
    const { unmount } = render(
      <MemoryRouter initialEntries={["/login"]}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>
    );

    // Default Quick Login ON: displays role sections & hides email/password inputs
    const toggle = screen.getByRole("switch", { name: /quick login/i });
    expect(toggle).toBeChecked();
    expect(await screen.findByText("Field Representatives")).toBeInTheDocument();
    expect(screen.getByText("Managers")).toBeInTheDocument();
    expect(screen.getByText("Admins")).toBeInTheDocument();
    expect(screen.queryByLabelText(/work email/i)).not.toBeInTheDocument();

    // Toggling Quick Login OFF renders standard Work Email + Password form
    await user.click(toggle);
    expect(toggle).not.toBeChecked();
    expect(await screen.findByLabelText(/work email/i)).toBeInTheDocument();
    await user.type(screen.getByLabelText(/work email/i), "rep.test@khaatavoice.in");
    await user.type(screen.getByLabelText(/password/i), "wrong");
    await user.click(screen.getByRole("button", { name: /sign in/i }));
    expect(await screen.findByText(/invalid email or password/i)).toBeInTheDocument();

    // Toggle Quick Login back ON and sign in by clicking user card
    await user.click(toggle);
    const repCard = await screen.findByRole("button", { name: /ravi field rep/i });
    await user.click(repCard);
    expect(await screen.findByText(/user account is suspended/i)).toBeInTheDocument();

    await user.click(repCard);
    expect(await screen.findByText(/welcome, ravi field rep/i)).toBeInTheDocument();
    expect(screen.getByText(/DB: GCP_LIVE/i)).toBeInTheDocument();
    expect(screen.getByText(/ERP: LIVE_ODOO_ERP/i)).toBeInTheDocument();
    expect(await screen.findByText("Kumar Stores")).toBeInTheDocument();
    expect(screen.getByText("Lakshmi Traders")).toBeInTheDocument();

    // Verify standard credential sign-in also navigates cleanly when Quick Login is toggled OFF
    localStorage.clear();
    unmount();
    render(
      <MemoryRouter initialEntries={["/login"]}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>
    );
    await user.click(screen.getByRole("switch", { name: /quick login/i }));
    await user.type(await screen.findByLabelText(/work email/i), "rep.test@khaatavoice.in");
    await user.type(screen.getByLabelText(/password/i), "Pass#2026");
    await user.click(screen.getByRole("button", { name: /sign in/i }));
    expect(await screen.findByText(/welcome, ravi field rep/i)).toBeInTheDocument();
  });

  it("filters live retailers by CREDIT_HOLD status", async () => {
    localStorage.setItem("khaatavoice_access_token", "valid-token");
    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL) => {
        const url = String(input);
        if (url.endsWith("/api/v1/system/status")) return mockJsonResponse(SYSTEM_STATUS);
        if (url.endsWith("/api/v1/auth/me")) return mockJsonResponse(REP_USER);
        if (url.endsWith("/api/v1/notifications")) return mockJsonResponse({ count: 0, unread_count: 0, notifications: [] });
        if (url.startsWith("/api/v1/retailers")) return mockJsonResponse(SAMPLE_RETAILERS);
        return mockJsonResponse({});
      })
    );

    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={["/retailers"]}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>
    );

    expect(await screen.findByText("Kumar Stores")).toBeInTheDocument();
    expect(screen.getByText("Lakshmi Traders")).toBeInTheDocument();

    await user.selectOptions(screen.getByLabelText(/filter by account status/i), "CREDIT_HOLD");
    expect(screen.queryByText("Kumar Stores")).not.toBeInTheDocument();
    expect(screen.getByText("Lakshmi Traders")).toBeInTheDocument();
  });

  it("supports pre-commit edits invalidating prior confirmation and locks COMPLETED transactions", async () => {
    localStorage.setItem("khaatavoice_access_token", "valid-token");
    let currentTxn = {
      id: "txn_review_1",
      external_erp_transaction_id: null as string | null,
      retailer_id: "KV-RET-001",
      representative_id: "usr_rep_1",
      transaction_type: "CASH_PAYMENT",
      cash_received: "10000.00",
      return_amount: "0.00",
      return_type: "none",
      currency: "INR",
      transaction_status: "CONFIRMED",
      transaction_version: 1,
      confirmation_id: "cnf_1" as string | null,
      policy_validation_id: "val_1" as string | null,
      idempotency_key: "idem_review_1",
      notes: null,
      created_at: "2026-12-05T11:00:00Z",
      committed_at: null as string | null,
      updated_at: "2026-12-05T11:01:00Z",
    };

    const ledgerSnap = {
      retailer: SAMPLE_RETAILERS.retailers[0],
      outstanding_balance: "6500.00",
      credit_limit: "50000.00",
      available_credit: "43500.00",
      credit_overage: "0.00",
      credit_utilization_pct: 13.0,
      account_status: "ACTIVE",
      currency: "INR",
      seed_policy: { use_partner_credit_limit: true, credit_limit: "50000.00", trust_level: "normal", source: "ODOO_LIVE" },
      recent_invoices: [],
      recent_payments: [],
      recent_returns: [],
      recent_transactions: [],
      integration_mode: "LIVE_ODOO_ERP",
      retrieved_at: "2026-12-05T11:02:00Z",
    };

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || "GET";
        if (url.endsWith("/api/v1/system/status")) return mockJsonResponse(SYSTEM_STATUS);
        if (url.endsWith("/api/v1/auth/me")) return mockJsonResponse(REP_USER);
        if (url.endsWith("/api/v1/notifications")) return mockJsonResponse({ count: 0, unread_count: 0, notifications: [] });
        if (url.endsWith("/api/v1/retailers/KV-RET-001/ledger")) return mockJsonResponse(ledgerSnap);
        if (url.endsWith("/api/v1/transactions/txn_review_1") && method === "GET") {
          return mockJsonResponse({ transaction: currentTxn, confirmations: [] });
        }
        if (url.endsWith("/api/v1/transactions/txn_review_1") && method === "PATCH") {
          currentTxn = {
            ...currentTxn,
            cash_received: "12000.00",
            transaction_version: 2,
            transaction_status: "DRAFT",
            confirmation_id: null,
            policy_validation_id: null,
          };
          return mockJsonResponse({ transaction: currentTxn, invalidated_confirmations: 1 });
        }
        return mockJsonResponse({});
      })
    );

    const user = userEvent.setup();
    const { unmount } = render(
      <MemoryRouter initialEntries={["/transactions/txn_review_1"]}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>
    );

    // Pre-commit edit visible
    const editBtn = await screen.findByRole("button", { name: /edit before commit/i });
    await user.click(editBtn);

    const cashInput = screen.getByLabelText(/cash received/i);
    await user.clear(cashInput);
    await user.type(cashInput, "12000");
    await user.click(screen.getByRole("button", { name: /save correction/i }));

    expect(await screen.findByText(/updated to version v2/i)).toBeInTheDocument();
    expect(screen.getByText(/1 prior confirmation\(s\) invalidated/i)).toBeInTheDocument();

    // Commit button must remain disabled without active confirmation on v2
    expect(screen.getByRole("button", { name: /commit to live odoo erp/i })).toBeDisabled();

    // Verify COMPLETED transaction locks editing completely
    unmount();
    currentTxn = {
      ...currentTxn,
      transaction_status: "COMPLETED",
      external_erp_transaction_id: "PAY:99",
      committed_at: "2026-12-05T11:10:00Z",
    };

    render(
      <MemoryRouter initialEntries={["/transactions/txn_review_1"]}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>
    );

    await waitFor(() => {
      expect(screen.getByText(/committed & immutable in live odoo erp/i)).toBeInTheDocument();
    });
    expect(screen.queryByRole("button", { name: /edit before commit/i })).not.toBeInTheDocument();
    expect(screen.getAllByText("PAY:99").length).toBeGreaterThanOrEqual(1);
  });

  it("requires rep confirmation before allowing HITL manager escalation on TransactionReviewPage", async () => {
    localStorage.setItem("khaatavoice_access_token", "valid-token");
    let escalatedPayload: Record<string, unknown> | null = null;
    let currentTxn = {
      id: "txn_hitl_gate",
      external_erp_transaction_id: null as string | null,
      retailer_id: "KV-RET-001",
      representative_id: "usr_rep_1",
      transaction_type: "DAMAGED_GOODS_RETURN",
      cash_received: "0.00",
      return_amount: "2000.00",
      return_type: "damaged_goods",
      currency: "INR",
      transaction_status: "AWAITING_MANAGER_APPROVAL",
      transaction_version: 1,
      confirmation_id: null as string | null,
      policy_validation_id: "val_hitl_1",
      idempotency_key: "idem_hitl_gate",
      notes: null,
      created_at: "2026-12-06T10:00:00Z",
      committed_at: null as string | null,
      updated_at: "2026-12-06T10:01:00Z",
    };
    let confirmations: unknown[] = [];

    const ledgerSnap = {
      retailer: SAMPLE_RETAILERS.retailers[0],
      outstanding_balance: "6500.00",
      credit_limit: "50000.00",
      available_credit: "43500.00",
      credit_overage: "0.00",
      credit_utilization_pct: 13.0,
      account_status: "ACTIVE",
      currency: "INR",
      seed_policy: { use_partner_credit_limit: true, credit_limit: "50000.00", trust_level: "normal", source: "ODOO_LIVE" },
      recent_invoices: [],
      recent_payments: [],
      recent_returns: [],
      recent_transactions: [],
      integration_mode: "LIVE_ODOO_ERP",
      retrieved_at: "2026-12-06T10:02:00Z",
    };

    vi.stubGlobal(
      "fetch",
      vi.fn(async (input: RequestInfo | URL, init?: RequestInit) => {
        const url = String(input);
        const method = init?.method || "GET";
        if (url.endsWith("/api/v1/system/status")) return mockJsonResponse(SYSTEM_STATUS);
        if (url.endsWith("/api/v1/auth/me")) return mockJsonResponse(REP_USER);
        if (url.endsWith("/api/v1/notifications")) return mockJsonResponse({ count: 0, unread_count: 0, notifications: [] });
        if (url.endsWith("/api/v1/retailers/KV-RET-001/ledger")) return mockJsonResponse(ledgerSnap);
        if (url.endsWith("/api/v1/transactions/txn_hitl_gate") && method === "GET") {
          return mockJsonResponse({ transaction: currentTxn, confirmations });
        }
        if (url.endsWith("/api/v1/transactions/txn_hitl_gate/confirm") && method === "POST") {
          const conf = {
            id: "cnf_hitl_1",
            transaction_id: "txn_hitl_gate",
            transaction_version: 1,
            confirmation_text: "Confirmed Kumar Stores return ₹2000",
            confirmation_status: "CONFIRMED",
            confirmed_by: "usr_rep_1",
            confirmed_at: "2026-12-06T10:03:00Z",
            created_at: "2026-12-06T10:03:00Z",
          };
          currentTxn = { ...currentTxn, confirmation_id: conf.id };
          confirmations = [conf];
          return mockJsonResponse({ transaction: currentTxn, confirmation: conf });
        }
        if (url.endsWith("/api/v1/approvals/escalate") && method === "POST") {
          escalatedPayload = JSON.parse(String(init?.body || "{}"));
          return mockJsonResponse({ id: "exc_hitl_1", approval_status: "PENDING" }, 201);
        }
        return mockJsonResponse({});
      })
    );

    const user = userEvent.setup();
    render(
      <MemoryRouter initialEntries={["/transactions/txn_hitl_gate"]}>
        <AuthProvider>
          <AppRoutes />
        </AuthProvider>
      </MemoryRouter>
    );

    const escalateBtn = await screen.findByRole("button", { name: /escalate for manager approval/i });
    expect(escalateBtn).toBeDisabled();
    expect(screen.getByText(/confirm version v1 above before escalating/i)).toBeInTheDocument();

    await user.click(screen.getByRole("button", { name: /confirm version v1/i }));
    await waitFor(() => expect(escalateBtn).toBeEnabled());

    await user.click(escalateBtn);
    await waitFor(() => expect(screen.getByText(/escalated to sales manager \(exc_hitl_1\)/i)).toBeInTheDocument());
    expect(escalatedPayload).toMatchObject({
      transaction_id: "txn_hitl_gate",
      confirmation_id: "cnf_hitl_1",
    });
  });
});
