import React, { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import { ArrowLeft, PlusCircle, RefreshCw } from "lucide-react";
import { api, ApiError, formatDateTime, formatINR } from "../api/client";
import { EmptyState, ErrorBanner, LoadingState } from "../components/FeedbackStates";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import type { ERPLedgerSnapshot } from "../types/api";

export const RetailerDetailPage: React.FC = () => {
  const { retailerId = "" } = useParams();
  const { hasPermission } = useAuth();
  const [ledger, setLedger] = useState<ERPLedgerSnapshot | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadLedger = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const snap = await api.retailers.ledger(retailerId);
      setLedger(snap);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load live retailer ledger.");
    } finally {
      setLoading(false);
    }
  }, [retailerId]);

  useEffect(() => {
    loadLedger();
  }, [loadLedger]);

  const canCreateDraft = hasPermission("transaction:create:draft");

  return (
    <div className="stack-md">
      <div className="row-between">
        <Link to="/retailers" className="btn btn-secondary btn-sm">
          <ArrowLeft size={14} />
          Back to Retailers
        </Link>
        <div className="row-gap">
          <button type="button" className="btn btn-secondary btn-sm" onClick={loadLedger} disabled={loading}>
            <RefreshCw size={14} />
            Refresh Live Odoo Ledger
          </button>
          {canCreateDraft && ledger && (
            <Link
              to={`/transactions/new?retailer=${encodeURIComponent(ledger.retailer.id)}`}
              className="btn btn-primary btn-sm"
            >
              <PlusCircle size={14} />
              Record Transaction
            </Link>
          )}
        </div>
      </div>

      {error && <ErrorBanner message={error} onRetry={loadLedger} />}

      {loading ? (
        <LoadingState message="Retrieving live Odoo 19.0 ledger snapshot..." />
      ) : !ledger ? null : (
        <>
          <div className="card">
            <div className="row-between" style={{ marginBottom: 14 }}>
              <div>
                <h2 className="page-title" style={{ fontSize: "1.35rem" }}>
                  {ledger.retailer.name}
                </h2>
                <div className="mono" style={{ color: "var(--color-text-muted)", marginTop: 2 }}>
                  {ledger.retailer.id} · Odoo Partner #{ledger.retailer.odoo_partner_id} · Retrieved{" "}
                  {formatDateTime(ledger.retrieved_at)}
                </div>
              </div>
              <div className="row-gap">
                <StatusBadge value={ledger.account_status} />
                <StatusBadge value={ledger.integration_mode} />
              </div>
            </div>

            <div className="kpi-grid" style={{ marginBottom: 12 }}>
              <div className="kpi-card">
                <div className="kpi-label">Outstanding Balance</div>
                <div className="kpi-value">{formatINR(ledger.outstanding_balance)}</div>
                <div className="kpi-sub">
                  {Number(ledger.advance_credit || 0) > 0
                    ? `Advance credit: ${formatINR(ledger.advance_credit || 0)}`
                    : Number(ledger.uninvoiced_orders_total || 0) > 0
                      ? `+ ${formatINR(ledger.uninvoiced_orders_total || 0)} uninvoiced orders`
                      : "Authoritative Odoo receivable"}
                </div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Credit Limit</div>
                <div className="kpi-value">{formatINR(ledger.credit_limit)}</div>
                <div className="kpi-sub">Policy source: {ledger.seed_policy.source}</div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Available Credit</div>
                <div className="kpi-value">{formatINR(ledger.available_credit)}</div>
                <div className="kpi-sub">
                  {Number(ledger.credit_overage) > 0
                    ? `Over limit by ${formatINR(ledger.credit_overage)}`
                    : "Within credit policy"}
                </div>
              </div>
              <div className="kpi-card">
                <div className="kpi-label">Utilization</div>
                <div className="kpi-value">{ledger.credit_utilization_pct.toFixed(1)}%</div>
                <div className="kpi-sub">Trust level: {ledger.seed_policy.trust_level}</div>
              </div>
            </div>

            <div className="progress-track">
              <div
                className="progress-fill"
                style={{
                  width: `${Math.min(100, ledger.credit_utilization_pct)}%`,
                  background:
                    ledger.account_status === "CREDIT_HOLD" || ledger.credit_utilization_pct >= 95
                      ? "var(--color-danger)"
                      : ledger.credit_utilization_pct >= 75
                        ? "#d97706"
                        : "var(--color-primary)",
                }}
              />
            </div>
          </div>

          <section className="card">
            <div className="card-header">
              <div>
                <h3 className="card-title">Live Odoo Transaction History</h3>
                <p className="card-subtitle">
                  Invoices ({ledger.recent_invoices.length}) · Payments ({ledger.recent_payments.length}) ·
                  Returns ({ledger.recent_returns.length})
                </p>
              </div>
            </div>

            {ledger.recent_transactions.length === 0 ? (
              <EmptyState title="No ERP ledger entries" description="No posted invoices, payments, or credit notes yet." />
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>ERP Document</th>
                      <th>Type</th>
                      <th>Date</th>
                      <th>Amount</th>
                      <th>State</th>
                      <th>Reference / Idempotency</th>
                    </tr>
                  </thead>
                  <tbody>
                    {ledger.recent_transactions.map((rec) => (
                      <tr key={rec.erp_transaction_id}>
                        <td className="mono" style={{ fontWeight: 700 }}>
                          {rec.erp_document_number}
                        </td>
                        <td>
                          <StatusBadge
                            value={rec.record_type}
                            variant={
                              rec.record_type === "PAYMENT"
                                ? "success"
                                : rec.record_type === "RETURN_CREDIT_NOTE"
                                  ? "warning"
                                  : "info"
                            }
                          />
                        </td>
                        <td>{rec.date || "—"}</td>
                        <td style={{ fontWeight: 700 }}>{formatINR(rec.amount)}</td>
                        <td>{rec.state}</td>
                        <td className="mono" style={{ color: "var(--color-text-muted)" }}>
                          {rec.reference || "—"}
                        </td>
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            )}
          </section>
        </>
      )}
    </div>
  );
};
