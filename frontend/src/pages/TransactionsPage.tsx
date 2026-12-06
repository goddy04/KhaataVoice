import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { Eye, PlusCircle, RefreshCw } from "lucide-react";
import { api, ApiError, formatDateTime, formatINR } from "../api/client";
import { EmptyState, ErrorBanner, LoadingState } from "../components/FeedbackStates";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import type { TransactionRecord } from "../types/api";

const STATUS_OPTIONS = [
  "ALL",
  "DRAFT",
  "AWAITING_CONFIRMATION",
  "CONFIRMED",
  "AWAITING_MANAGER_APPROVAL",
  "APPROVED",
  "COMPLETED",
  "REJECTED",
  "FAILED",
];

export const TransactionsPage: React.FC = () => {
  const { hasPermission } = useAuth();
  const [transactions, setTransactions] = useState<TransactionRecord[]>([]);
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [retailerQuery, setRetailerQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadTransactions = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.transactions.list({
        status: statusFilter === "ALL" ? undefined : statusFilter,
        limit: 100,
      });
      setTransactions(res.transactions);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load transactions.");
    } finally {
      setLoading(false);
    }
  }, [statusFilter]);

  useEffect(() => {
    loadTransactions();
  }, [loadTransactions]);

  const visible = transactions.filter((t) =>
    retailerQuery.trim()
      ? t.retailer_id.toLowerCase().includes(retailerQuery.trim().toLowerCase()) ||
        t.id.toLowerCase().includes(retailerQuery.trim().toLowerCase()) ||
        (t.notes || "").toLowerCase().includes(retailerQuery.trim().toLowerCase())
      : true
  );
  const canCreateDraft = hasPermission("transaction:create:draft");

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h2 className="page-title">Transactions</h2>
          <p className="page-description">
            Review drafts, run policy validation, confirm read-backs, and track live Odoo commits
          </p>
        </div>
        <div className="row-gap">
          <button type="button" className="btn btn-secondary" onClick={loadTransactions} disabled={loading}>
            <RefreshCw size={15} />
            Refresh
          </button>
          {canCreateDraft && (
            <Link to="/transactions/new" className="btn btn-primary">
              <PlusCircle size={15} />
              New Draft
            </Link>
          )}
        </div>
      </div>

      <div className="card">
        <div className="row-gap">
          <input
            type="search"
            aria-label="Filter by retailer or transaction ID"
            className="form-input"
            style={{ flex: "1 1 240px" }}
            placeholder="Filter by retailer code (KV-RET-001) or transaction ID..."
            value={retailerQuery}
            onChange={(e) => setRetailerQuery(e.target.value)}
          />
          <select
            aria-label="Filter by transaction status"
            className="form-select"
            style={{ width: "auto", minWidth: 220 }}
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            {STATUS_OPTIONS.map((opt) => (
              <option key={opt} value={opt}>
                {opt === "ALL" ? "All Statuses" : opt.replace(/_/g, " ")}
              </option>
            ))}
          </select>
        </div>
      </div>

      {error && <ErrorBanner message={error} onRetry={loadTransactions} />}

      {loading ? (
        <LoadingState message="Loading transactions..." />
      ) : visible.length === 0 ? (
        <div className="card">
          <EmptyState
            title="No transactions match your filter"
            description="Try selecting All Statuses or create a new draft transaction."
            action={
              canCreateDraft ? (
                <Link to="/transactions/new" className="btn btn-primary btn-sm">
                  Create Draft
                </Link>
              ) : undefined
            }
          />
        </div>
      ) : (
        <div className="card">
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Transaction</th>
                  <th>Retailer</th>
                  <th>Type</th>
                  <th>Cash / Order</th>
                  <th>Return</th>
                  <th>Reason / Notes</th>
                  <th>Status</th>
                  <th>ERP Reference</th>
                  <th>Updated</th>
                  <th>Action</th>
                </tr>
              </thead>
              <tbody>
                {visible.map((t) => (
                  <tr key={t.id}>
                    <td>
                      <Link to={`/transactions/${encodeURIComponent(t.id)}`} className="mono" style={{ fontWeight: 700 }}>
                        {t.id}
                      </Link>
                      <div style={{ fontSize: "0.76rem", color: "var(--color-text-muted)" }}>v{t.transaction_version}</div>
                    </td>
                    <td>
                      <Link to={`/retailers/${encodeURIComponent(t.retailer_id)}`}>{t.retailer_id}</Link>
                    </td>
                    <td style={{ fontSize: "0.82rem" }}>{t.transaction_type.replace(/_/g, " ")}</td>
                    <td style={{ fontWeight: 700 }}>
                      {t.transaction_type === "SALES_ORDER" && Number(t.order_total || 0) > 0 ? (
                        <span>
                          {formatINR(t.order_total || 0)}{" "}
                          <small style={{ color: "var(--color-text-muted)", fontWeight: 500 }}>
                            ({t.order_items?.length || 0} SKU{(t.order_items?.length || 0) === 1 ? "" : "s"})
                          </small>
                        </span>
                      ) : (
                        formatINR(t.cash_received)
                      )}
                    </td>
                    <td>
                      {Number(t.return_amount) > 0 ? (
                        <span>
                          {formatINR(t.return_amount)} <small>({t.return_type.replace(/_/g, " ")})</small>
                        </span>
                      ) : (
                        "—"
                      )}
                    </td>
                    <td
                      style={{
                        fontSize: "0.82rem",
                        color: t.notes ? "var(--color-text-primary)" : "var(--color-text-muted)",
                        maxWidth: 220,
                        overflow: "hidden",
                        textOverflow: "ellipsis",
                        whiteSpace: "nowrap",
                      }}
                      title={t.notes || undefined}
                    >
                      {t.notes || "—"}
                    </td>
                    <td>
                      <StatusBadge value={t.transaction_status} />
                    </td>
                    <td className="mono">{t.external_erp_transaction_id || "—"}</td>
                    <td style={{ fontSize: "0.8rem", color: "var(--color-text-muted)" }}>
                      {formatDateTime(t.updated_at)}
                    </td>
                    <td>
                      <Link to={`/transactions/${encodeURIComponent(t.id)}`} className="btn btn-secondary btn-sm">
                        <Eye size={14} />
                        Review
                      </Link>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </div>
      )}
    </div>
  );
};
