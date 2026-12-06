import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { ArrowRight, Mic, PlusCircle, RefreshCw, Store } from "lucide-react";
import { api, ApiError, formatDateTime, formatINR } from "../api/client";
import { EmptyState, ErrorBanner, LoadingState } from "../components/FeedbackStates";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import type { ERPRetailerSummary, HITLException, TransactionRecord } from "../types/api";

export const DashboardPage: React.FC = () => {
  const { user, hasPermission } = useAuth();
  const [retailers, setRetailers] = useState<ERPRetailerSummary[]>([]);
  const [transactions, setTransactions] = useState<TransactionRecord[]>([]);
  const [approvals, setApprovals] = useState<HITLException[]>([]);
  const [erpMode, setErpMode] = useState<string>("LIVE_ODOO_ERP");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadData = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [retRes, txnRes, appRes] = await Promise.all([
        api.retailers.list(),
        api.transactions.list({ limit: 25 }),
        api.approvals.list("PENDING").catch(() => ({ count: 0, approvals: [] })),
      ]);
      setRetailers(retRes.retailers);
      setErpMode(retRes.integration_mode);
      setTransactions(txnRes.transactions);
      setApprovals(appRes.approvals);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load dashboard data.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadData();
  }, [loadData]);

  const todayPrefix = new Date().toISOString().slice(0, 10);
  const todayTxns = transactions.filter((t) => t.created_at.startsWith(todayPrefix));
  const completedToday = todayTxns.filter((t) => t.transaction_status === "COMPLETED");
  const todayCash = completedToday.reduce((sum, t) => sum + Number(t.cash_received || 0), 0);
  const todayReturns = completedToday.reduce((sum, t) => sum + Number(t.return_amount || 0), 0);
  const totalCompleted = transactions.filter((t) => t.transaction_status === "COMPLETED").length;

  const canCreateDraft = hasPermission("transaction:create:draft");
  const canUseVoice = hasPermission("agent:session:use");

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h2 className="page-title">Welcome, {user?.name}</h2>
          <p className="page-description">
            {user?.role.replace(/_/g, " ")} · Distributor <span className="mono">{user?.assigned_distributor}</span> ·
            Live ERP Mode: <strong>{erpMode}</strong>
          </p>
        </div>

        <div className="row-gap">
          <button type="button" className="btn btn-secondary" onClick={loadData} disabled={loading}>
            <RefreshCw size={16} />
            Refresh Live ERP
          </button>
          {canUseVoice && (
            <Link to="/voice" className="btn btn-primary">
              <Mic size={16} />
              Start Voice Transaction
            </Link>
          )}
          {canCreateDraft && (
            <Link to="/transactions/new" className="btn btn-secondary">
              <PlusCircle size={16} />
              Manual Draft
            </Link>
          )}
        </div>
      </div>

      {error && <ErrorBanner message={error} onRetry={loadData} />}

      {loading ? (
        <LoadingState message="Syncing live Odoo retailers & operational transactions..." />
      ) : (
        <>
          {/* Daily & Operational KPI Cards */}
          <div className="kpi-grid">
            <div className="kpi-card">
              <div className="kpi-label">Today&apos;s Cash Collected</div>
              <div className="kpi-value">{formatINR(todayCash)}</div>
              <div className="kpi-sub">{completedToday.length} completed today</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Today&apos;s Returns</div>
              <div className="kpi-value">{formatINR(todayReturns)}</div>
              <div className="kpi-sub">Damaged & product returns</div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Assigned Retailers</div>
              <div className="kpi-value">{retailers.length}</div>
              <div className="kpi-sub">
                {retailers.filter((r) => r.account_status === "CREDIT_HOLD").length} on credit hold
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Pending HITL Approvals</div>
              <div className="kpi-value">{approvals.length}</div>
              <div className="kpi-sub">{totalCompleted} total committed txns</div>
            </div>
          </div>

          {/* Assigned Retailers (Live Odoo) */}
          <section className="card">
            <div className="card-header">
              <div>
                <h3 className="card-title">Assigned Retailers (Live Odoo Ledger)</h3>
                <p className="card-subtitle">Real-time balances & credit limits pulled directly from Odoo 19.0</p>
              </div>
              <Link to="/retailers" className="btn btn-secondary btn-sm">
                View All Retailers
                <ArrowRight size={14} />
              </Link>
            </div>

            {retailers.length === 0 ? (
              <EmptyState
                title="No retailers assigned"
                description="Ask your Distributor Administrator to assign retailers to your profile."
              />
            ) : (
              <div className="retailer-grid">
                {retailers.slice(0, 6).map((r) => {
                  const bal = Number(r.outstanding_balance || 0);
                  const lim = Number(r.credit_limit || 0);
                  const pct = lim > 0 ? Math.min(100, Math.round((bal / lim) * 100)) : 0;
                  const barColor =
                    r.account_status === "CREDIT_HOLD" || pct >= 95
                      ? "var(--color-danger)"
                      : pct >= 75
                        ? "#d97706"
                        : "var(--color-primary)";
                  return (
                    <div
                      key={r.id}
                      style={{
                        border: "1px solid var(--color-border)",
                        borderRadius: "var(--radius-md)",
                        padding: 14,
                        display: "flex",
                        flexDirection: "column",
                        gap: 10,
                      }}
                    >
                      <div className="row-between">
                        <div>
                          <div style={{ fontWeight: 700 }}>{r.name}</div>
                          <div className="mono" style={{ color: "var(--color-text-muted)" }}>
                            {r.id}
                          </div>
                        </div>
                        <StatusBadge value={r.account_status} />
                      </div>

                      <div className="row-between" style={{ fontSize: "0.85rem" }}>
                        <span style={{ color: "var(--color-text-secondary)" }}>Outstanding</span>
                        <strong>{formatINR(r.outstanding_balance)}</strong>
                      </div>
                      <div className="row-between" style={{ fontSize: "0.85rem" }}>
                        <span style={{ color: "var(--color-text-secondary)" }}>Credit Limit</span>
                        <span>{formatINR(r.credit_limit)}</span>
                      </div>

                      <div>
                        <div className="progress-track">
                          <div className="progress-fill" style={{ width: `${pct}%`, background: barColor }} />
                        </div>
                        <div
                          className="row-between"
                          style={{ fontSize: "0.76rem", color: "var(--color-text-muted)", marginTop: 4 }}
                        >
                          <span>{pct}% utilized</span>
                          <span>Avail: {formatINR(r.available_credit)}</span>
                        </div>
                      </div>

                      <div className="row-between" style={{ marginTop: 2 }}>
                        <Link to={`/retailers/${encodeURIComponent(r.id)}`} className="btn btn-secondary btn-sm">
                          <Store size={14} />
                          Live Ledger
                        </Link>
                        {canCreateDraft && (
                          <Link
                            to={`/transactions/new?retailer=${encodeURIComponent(r.id)}`}
                            className="btn btn-primary btn-sm"
                          >
                            Record Txn
                          </Link>
                        )}
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          <div className="grid-2">
            {/* Recent Transactions */}
            <section className="card">
              <div className="card-header">
                <div>
                  <h3 className="card-title">Recent Transactions</h3>
                  <p className="card-subtitle">Click any transaction to inspect or complete confirmation</p>
                </div>
                <Link to="/transactions" className="btn btn-secondary btn-sm">
                  All Transactions
                </Link>
              </div>

              {transactions.length === 0 ? (
                <EmptyState
                  title="No transactions yet"
                  description="Create your first transaction draft to start collecting payments or returns."
                  action={
                    canCreateDraft ? (
                      <Link to="/transactions/new" className="btn btn-primary btn-sm">
                        Create Transaction Draft
                      </Link>
                    ) : undefined
                  }
                />
              ) : (
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Retailer</th>
                        <th>Cash / Return</th>
                        <th>Status</th>
                        <th>Updated</th>
                      </tr>
                    </thead>
                    <tbody>
                      {transactions.slice(0, 6).map((t) => (
                        <tr key={t.id}>
                          <td>
                            <Link to={`/transactions/${encodeURIComponent(t.id)}`} style={{ fontWeight: 600 }}>
                              {t.retailer_id}
                            </Link>
                            <div className="mono" style={{ color: "var(--color-text-muted)" }}>
                              {t.id} (v{t.transaction_version})
                            </div>
                          </td>
                          <td>
                            <div>{formatINR(t.cash_received)}</div>
                            {Number(t.return_amount) > 0 && (
                              <div style={{ fontSize: "0.78rem", color: "var(--color-warning)" }}>
                                Ret: {formatINR(t.return_amount)}
                              </div>
                            )}
                          </td>
                          <td>
                            <StatusBadge value={t.transaction_status} />
                          </td>
                          <td style={{ fontSize: "0.8rem", color: "var(--color-text-muted)" }}>
                            {formatDateTime(t.updated_at)}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              )}
            </section>

            {/* Pending Approvals */}
            <section className="card">
              <div className="card-header">
                <div>
                  <h3 className="card-title">Pending HITL Approvals</h3>
                  <p className="card-subtitle">Policy-escalated exceptions awaiting Sales Manager decision</p>
                </div>
              </div>

              {approvals.length === 0 ? (
                <EmptyState
                  title="No pending approvals"
                  description="All policy-compliant transactions are clear to confirm and commit."
                />
              ) : (
                <div className="stack-sm">
                  {approvals.slice(0, 6).map((exc) => (
                    <div
                      key={exc.id}
                      style={{
                        border: "1px solid var(--color-border)",
                        borderRadius: "var(--radius-md)",
                        padding: 12,
                      }}
                    >
                      <div className="row-between">
                        <Link
                          to={`/transactions/${encodeURIComponent(exc.transaction_id)}`}
                          style={{ fontWeight: 700 }}
                        >
                          {exc.retailer_id} · <span className="mono">{exc.transaction_id}</span>
                        </Link>
                        <StatusBadge value={exc.approval_status} />
                      </div>
                      <div style={{ fontSize: "0.84rem", color: "var(--color-text-secondary)", marginTop: 4 }}>
                        {exc.exception_reason}
                      </div>
                      <div style={{ fontSize: "0.76rem", color: "var(--color-text-muted)", marginTop: 4 }}>
                        Policy: <span className="mono">{exc.policy_id}</span> · {formatDateTime(exc.created_at)}
                      </div>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </div>
        </>
      )}
    </div>
  );
};
