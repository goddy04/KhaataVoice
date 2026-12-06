import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { RefreshCw, Search, Store } from "lucide-react";
import { api, ApiError, formatINR } from "../api/client";
import { EmptyState, ErrorBanner, LoadingState } from "../components/FeedbackStates";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import type { ERPRetailerSummary } from "../types/api";

export const RetailersPage: React.FC = () => {
  const { hasPermission } = useAuth();
  const [retailers, setRetailers] = useState<ERPRetailerSummary[]>([]);
  const [integrationMode, setIntegrationMode] = useState("LIVE_ODOO_ERP");
  const [search, setSearch] = useState("");
  const [statusFilter, setStatusFilter] = useState("ALL");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadRetailers = useCallback(async (query?: string) => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.retailers.list(query);
      setRetailers(res.retailers);
      setIntegrationMode(res.integration_mode);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Unable to load retailers from live ERP.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    loadRetailers();
  }, [loadRetailers]);

  const handleSearchSubmit = (e: React.FormEvent) => {
    e.preventDefault();
    loadRetailers(search);
  };

  const filtered = retailers.filter((r) =>
    statusFilter === "ALL" ? true : r.account_status === statusFilter
  );
  const canCreateDraft = hasPermission("transaction:create:draft");

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h2 className="page-title">Retailers & Live ERP Ledgers</h2>
          <p className="page-description">
            Authoritative retailer accounts, credit limits, and live receivables from Odoo 19.0
          </p>
        </div>
        <div className="row-gap">
          <StatusBadge value={integrationMode} />
          <button type="button" className="btn btn-secondary" onClick={() => loadRetailers(search)}>
            <RefreshCw size={15} />
            Sync Odoo
          </button>
        </div>
      </div>

      {/* Search & Status Filter */}
      <div className="card">
        <form onSubmit={handleSearchSubmit} className="row-gap">
          <div style={{ position: "relative", flex: "1 1 260px" }}>
            <Search
              size={16}
              style={{
                position: "absolute",
                left: 11,
                top: "50%",
                transform: "translateY(-50%)",
                color: "var(--color-text-muted)",
              }}
            />
            <input
              type="search"
              aria-label="Search retailers"
              className="form-input"
              style={{ paddingLeft: 36 }}
              placeholder="Search by retailer name or code (e.g. Kumar Stores, KV-RET-001)..."
              value={search}
              onChange={(e) => setSearch(e.target.value)}
            />
          </div>
          <select
            aria-label="Filter by account status"
            className="form-select"
            style={{ width: "auto", minWidth: 160 }}
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="ALL">All Statuses</option>
            <option value="ACTIVE">Active</option>
            <option value="CREDIT_HOLD">Credit Hold</option>
          </select>
          <button type="submit" className="btn btn-primary">
            Search
          </button>
        </form>
      </div>

      {error && <ErrorBanner message={error} onRetry={() => loadRetailers(search)} />}

      {loading ? (
        <LoadingState message="Fetching live retailer balances from Odoo ERP..." />
      ) : filtered.length === 0 ? (
        <div className="card">
          <EmptyState
            title="No matching retailers found"
            description="Adjust your search term or status filter."
          />
        </div>
      ) : (
        <div className="card">
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th>Retailer</th>
                  <th>Status</th>
                  <th>Outstanding Balance</th>
                  <th>Credit Limit</th>
                  <th>Available Credit</th>
                  <th>Actions</th>
                </tr>
              </thead>
              <tbody>
                {filtered.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <Link to={`/retailers/${encodeURIComponent(r.id)}`} style={{ fontWeight: 700 }}>
                        {r.name}
                      </Link>
                      <div className="mono" style={{ color: "var(--color-text-muted)" }}>
                        {r.id} · Odoo #{r.odoo_partner_id}
                      </div>
                    </td>
                    <td>
                      <StatusBadge value={r.account_status} />
                    </td>
                    <td style={{ fontWeight: 700 }}>
                      <div>{formatINR(r.outstanding_balance)}</div>
                      {Number(r.advance_credit || 0) > 0 && (
                        <div style={{ fontSize: "0.75rem", color: "var(--color-primary)", fontWeight: 600 }}>
                          Advance credit: {formatINR(r.advance_credit || 0)}
                        </div>
                      )}
                      {Number(r.uninvoiced_orders_total || 0) > 0 && (
                        <div style={{ fontSize: "0.75rem", color: "#b45309", fontWeight: 600 }}>
                          + {formatINR(r.uninvoiced_orders_total || 0)} uninvoiced orders
                        </div>
                      )}
                    </td>
                    <td>{formatINR(r.credit_limit)}</td>
                    <td>
                      {Number(r.credit_overage) > 0 ? (
                        <span style={{ color: "var(--color-danger)", fontWeight: 700 }}>
                          Over by {formatINR(r.credit_overage)}
                        </span>
                      ) : (
                        formatINR(r.available_credit)
                      )}
                    </td>
                    <td>
                      <div className="row-gap">
                        <Link to={`/retailers/${encodeURIComponent(r.id)}`} className="btn btn-secondary btn-sm">
                          <Store size={14} />
                          Ledger
                        </Link>
                        {canCreateDraft && (
                          <Link
                            to={`/transactions/new?retailer=${encodeURIComponent(r.id)}`}
                            className="btn btn-primary btn-sm"
                          >
                            New Txn
                          </Link>
                        )}
                      </div>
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
