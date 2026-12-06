import React, { useCallback, useEffect, useState } from "react";
import { Link } from "react-router-dom";
import { CheckCircle2, RefreshCw, ShieldAlert, XCircle } from "lucide-react";
import { api, ApiError, formatDateTime, formatINR } from "../api/client";
import { EmptyState, ErrorBanner, LoadingState, SuccessBanner } from "../components/FeedbackStates";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import type { ApprovalDetailResponse, HITLException } from "../types/api";

export const ApprovalsPage: React.FC = () => {
  const { hasPermission } = useAuth();
  const canDecide = hasPermission("approval:decide");
  const canRead =
    hasPermission("approval:read:assigned") ||
    hasPermission("approval:read:distributor") ||
    hasPermission("approval:read:own");

  const [statusFilter, setStatusFilter] = useState<string>("PENDING");
  const [approvals, setApprovals] = useState<HITLException[]>([]);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [detail, setDetail] = useState<ApprovalDetailResponse | null>(null);

  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [submitting, setSubmitting] = useState(false);
  const [comment, setComment] = useState("");
  const [autoCommit, setAutoCommit] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  const loadList = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.approvals.list(statusFilter === "ALL" ? undefined : statusFilter);
      setApprovals(res.approvals);
      if (res.approvals.length > 0 && !res.approvals.some((a) => a.id === selectedId)) {
        setSelectedId(res.approvals[0].id);
      } else if (res.approvals.length === 0) {
        setSelectedId(null);
        setDetail(null);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load approval queue.");
    } finally {
      setLoading(false);
    }
  }, [selectedId, statusFilter]);

  useEffect(() => {
    if (canRead) loadList();
  }, [canRead, loadList]);

  useEffect(() => {
    if (!selectedId) {
      setDetail(null);
      return;
    }
    let active = true;
    setDetailLoading(true);
    api.approvals
      .detail(selectedId)
      .then((res) => {
        if (active) setDetail(res);
      })
      .catch((err) => {
        if (active) setError(err instanceof ApiError ? err.message : "Failed to load exception details.");
      })
      .finally(() => {
        if (active) setDetailLoading(false);
      });
    return () => {
      active = false;
    };
  }, [selectedId]);

  if (!canRead) {
    return (
      <div className="card">
        <ErrorBanner message="You do not have permission to view HITL approval queues." />
      </div>
    );
  }

  const handleDecision = async (action: "approve" | "reject") => {
    if (!detail) return;
    setError(null);
    setSuccessMsg(null);
    if (comment.trim().length < 3) {
      setError("A manager decision comment (at least 3 characters) is required for audit compliance.");
      return;
    }
    setSubmitting(true);
    try {
      const res =
        action === "approve"
          ? await api.approvals.approve(detail.exception.id, {
              comment: comment.trim(),
              auto_commit: autoCommit,
            })
          : await api.approvals.reject(detail.exception.id, { comment: comment.trim() });

      setComment("");
      setAutoCommit(false);
      setSuccessMsg(
        action === "approve"
          ? `Exception ${res.exception.id} approved.` +
              (res.erp_result
                ? ` Committed to live Odoo ERP: ${res.erp_result.erp_document_number || res.erp_result.erp_transaction_id}.`
                : " Transaction marked APPROVED and ready for commit.")
          : `Exception ${res.exception.id} rejected. Representative has been notified.`
      );
      await loadList();
      if (selectedId) {
        const refreshed = await api.approvals.detail(detail.exception.id);
        setDetail(refreshed);
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : `Failed to ${action} exception.`);
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h2 className="page-title">Manager HITL Approval Console</h2>
          <p className="page-description">
            Review credit-limit and return-cap policy exceptions enriched with live Odoo 19.0 ledger data
          </p>
        </div>
        <div className="row-gap">
          <select
            aria-label="Filter approval status"
            className="form-select"
            style={{ width: "auto", minWidth: 165 }}
            value={statusFilter}
            onChange={(e) => setStatusFilter(e.target.value)}
          >
            <option value="PENDING">Pending Review</option>
            <option value="APPROVED">Approved</option>
            <option value="REJECTED">Rejected</option>
            <option value="ALL">All Exceptions</option>
          </select>
          <button type="button" className="btn btn-secondary" onClick={loadList} disabled={loading}>
            <RefreshCw size={15} />
            Refresh
          </button>
        </div>
      </div>

      {error && <ErrorBanner message={error} onRetry={loadList} />}
      {successMsg && <SuccessBanner message={successMsg} />}

      {loading ? (
        <LoadingState message="Loading HITL approval queue..." />
      ) : approvals.length === 0 ? (
        <div className="card">
          <EmptyState
            title={`No ${statusFilter === "ALL" ? "" : statusFilter.toLowerCase()} HITL exceptions`}
            description="Policy-violating transactions escalated by field representatives will appear here."
          />
        </div>
      ) : (
        <div className="grid-2" style={{ alignItems: "start" }}>
          {/* Left: Exception Queue */}
          <section className="card stack-sm">
            <h3 className="card-title">Exception Queue ({approvals.length})</h3>
            {approvals.map((exc) => {
              const active = exc.id === selectedId;
              return (
                <button
                  key={exc.id}
                  type="button"
                  onClick={() => setSelectedId(exc.id)}
                  style={{
                    textAlign: "left",
                    padding: 13,
                    borderRadius: "var(--radius-md)",
                    border: active ? "2px solid var(--color-primary)" : "1px solid var(--color-border)",
                    background: active ? "var(--color-primary-tint)" : "var(--color-surface)",
                    cursor: "pointer",
                  }}
                >
                  <div className="row-between">
                    <strong>
                      {exc.retailer_id} · <span className="mono">{exc.id}</span>
                    </strong>
                    <StatusBadge value={exc.approval_status} />
                  </div>
                  <div style={{ fontSize: "0.84rem", color: "var(--color-text-secondary)", marginTop: 4 }}>
                    {exc.exception_reason}
                  </div>
                  <div style={{ fontSize: "0.75rem", color: "var(--color-text-muted)", marginTop: 4 }}>
                    Policy: <span className="mono">{exc.policy_id}</span> · {formatDateTime(exc.created_at)}
                  </div>
                </button>
              );
            })}
          </section>

          {/* Right: Enriched Live Odoo Context & Decision Form */}
          <section className="card stack-md">
            {detailLoading ? (
              <LoadingState message="Fetching live Odoo retailer ledger & transaction details..." />
            ) : !detail ? (
              <EmptyState title="Select an exception" description="Choose an item from the queue to inspect." />
            ) : (
              <>
                <div className="row-between">
                  <div>
                    <h3 className="card-title">Exception Review: {detail.exception.id}</h3>
                    <div style={{ fontSize: "0.82rem", color: "var(--color-text-muted)" }}>
                      Raised by {detail.representative?.name || detail.exception.representative_id} (
                      {detail.representative?.email || "—"})
                    </div>
                  </div>
                  <StatusBadge value={detail.exception.approval_status} />
                </div>

                <div className="alert alert-warning">
                  <ShieldAlert size={18} style={{ flexShrink: 0, marginTop: 2 }} />
                  <div>
                    <strong>
                      {detail.exception.exception_type === "POST_COMMIT_AMENDMENT"
                        ? "Post-Commit Amendment Request"
                        : `Policy Violation (${detail.exception.policy_id})`}
                      :
                    </strong>{" "}
                    {detail.exception.exception_reason}
                  </div>
                </div>

                {/* Side-by-Side Diff for Post-Commit Amendment Requests */}
                {detail.exception.exception_type === "POST_COMMIT_AMENDMENT" && detail.exception.proposed_amendment && (
                  <div
                    style={{
                      border: "1px solid #93c5fd",
                      borderRadius: "var(--radius-md)",
                      padding: 12,
                      background: "#eff6ff",
                    }}
                    className="stack-sm"
                  >
                    <strong style={{ color: "var(--color-info)" }}>
                      Proposed In-Place Correction (Odoo Doc:{" "}
                      <span className="mono">{detail.exception.proposed_amendment.current_erp_transaction_id}</span>)
                    </strong>
                    <div className="row-between" style={{ fontSize: "0.88rem" }}>
                      <span>Cash Received</span>
                      <strong>
                        {formatINR(detail.exception.proposed_amendment.current_cash_received)} →{" "}
                        <span style={{ color: "var(--color-primary)" }}>
                          {formatINR(detail.exception.proposed_amendment.proposed_cash_received)}
                        </span>
                      </strong>
                    </div>
                    <div className="row-between" style={{ fontSize: "0.88rem" }}>
                      <span>Return Amount</span>
                      <strong>
                        {formatINR(detail.exception.proposed_amendment.current_return_amount)} →{" "}
                        <span style={{ color: "var(--color-primary)" }}>
                          {formatINR(detail.exception.proposed_amendment.proposed_return_amount)}
                        </span>{" "}
                        ({detail.exception.proposed_amendment.proposed_return_type.replace(/_/g, " ")})
                      </strong>
                    </div>
                    <div style={{ fontSize: "0.78rem", color: "var(--color-text-secondary)" }}>
                      Approving resets &amp; updates this exact Odoo payment/credit note and KhaataVoice row in-place
                      (no duplicate entry created). Rejecting leaves the committed record untouched.
                    </div>
                  </div>
                )}

                {/* Proposed Transaction */}
                {detail.transaction && (
                  <div
                    style={{
                      border: "1px solid var(--color-border)",
                      borderRadius: "var(--radius-md)",
                      padding: 12,
                    }}
                    className="stack-sm"
                  >
                    <div className="row-between">
                      <strong>Proposed Transaction</strong>
                      <Link
                        to={`/transactions/${encodeURIComponent(detail.transaction.id)}`}
                        className="mono"
                        style={{ fontWeight: 700 }}
                      >
                        {detail.transaction.id} (v{detail.transaction.transaction_version})
                      </Link>
                    </div>
                    {detail.transaction.transaction_type === "SALES_ORDER" &&
                    detail.transaction.order_items &&
                    detail.transaction.order_items.length > 0 ? (
                      <>
                        <div className="row-between" style={{ fontSize: "0.88rem" }}>
                          <span>Sales Order Total</span>
                          <strong>{formatINR(detail.transaction.order_total || 0)}</strong>
                        </div>
                        <div className="stack-xs" style={{ fontSize: "0.82rem", color: "var(--color-text-secondary)" }}>
                          {detail.transaction.order_items.map((item, idx) => (
                            <div key={`${item.product_id}-${idx}`} className="row-between">
                              <span>
                                {item.product_name} ({item.sku || `#${item.product_id}`}) × {item.quantity} {item.uom}
                              </span>
                              <span className="mono">{formatINR(item.subtotal)}</span>
                            </div>
                          ))}
                        </div>
                      </>
                    ) : (
                      <>
                        <div className="row-between" style={{ fontSize: "0.88rem" }}>
                          <span>Cash Received</span>
                          <strong>{formatINR(detail.transaction.cash_received)}</strong>
                        </div>
                        <div className="row-between" style={{ fontSize: "0.88rem" }}>
                          <span>Return Amount</span>
                          <strong>
                            {formatINR(detail.transaction.return_amount)} (
                            {detail.transaction.return_type.replace(/_/g, " ")})
                          </strong>
                        </div>
                      </>
                    )}
                    <div className="row-between" style={{ fontSize: "0.88rem" }}>
                      <span>Transaction Status</span>
                      <StatusBadge value={detail.transaction.transaction_status} />
                    </div>
                  </div>
                )}

                {/* Supporting Live Odoo Ledger */}
                {detail.ledger && (
                  <div
                    style={{
                      border: "1px solid var(--color-border)",
                      borderRadius: "var(--radius-md)",
                      padding: 12,
                      background: "var(--color-surface-subtle)",
                    }}
                    className="stack-sm"
                  >
                    <div className="row-between">
                      <strong>Supporting Live Odoo Ledger: {detail.ledger.retailer.name}</strong>
                      <StatusBadge value={detail.ledger.account_status} />
                    </div>
                    <div className="row-between" style={{ fontSize: "0.88rem" }}>
                      <span>Outstanding Balance</span>
                      <strong>{formatINR(detail.ledger.outstanding_balance)}</strong>
                    </div>
                    <div className="row-between" style={{ fontSize: "0.88rem" }}>
                      <span>Credit Limit / Available</span>
                      <span>
                        {formatINR(detail.ledger.credit_limit)} /{" "}
                        <strong>{formatINR(detail.ledger.available_credit)}</strong>
                      </span>
                    </div>
                    <div className="row-between" style={{ fontSize: "0.82rem", color: "var(--color-text-muted)" }}>
                      <span>Utilization: {detail.ledger.credit_utilization_pct.toFixed(1)}%</span>
                      <StatusBadge value={detail.ledger.integration_mode} />
                    </div>
                  </div>
                )}

                {/* Decision Form (Sales Manager Only, Pending Only) */}
                {detail.exception.approval_status === "PENDING" ? (
                  canDecide ? (
                    <div className="form-stack">
                      <div className="form-field">
                        <label htmlFor="hitl-comment" className="form-label">
                          Manager Decision Comment (Required for BigQuery Audit)
                        </label>
                        <textarea
                          id="hitl-comment"
                          rows={3}
                          className="form-textarea"
                          placeholder="e.g. Verified damaged cartons with delivery supervisor; approved temporary credit override."
                          value={comment}
                          onChange={(e) => setComment(e.target.value)}
                          disabled={submitting}
                        />
                      </div>

                      {detail.exception.exception_type !== "POST_COMMIT_AMENDMENT" && (
                        <label style={{ display: "flex", alignItems: "center", gap: 8, fontSize: "0.86rem" }}>
                          <input
                            type="checkbox"
                            checked={autoCommit}
                            onChange={(e) => setAutoCommit(e.target.checked)}
                            disabled={submitting}
                          />
                          <span>
                            Auto-commit to live Odoo ERP immediately on approval (requires active rep confirmation;
                            defaults to off)
                          </span>
                        </label>
                      )}

                      <div className="row-gap">
                        <button
                          type="button"
                          className="btn btn-primary"
                          disabled={submitting}
                          onClick={() => handleDecision("approve")}
                        >
                          <CheckCircle2 size={16} />
                          {submitting
                            ? "Processing..."
                            : detail.exception.exception_type === "POST_COMMIT_AMENDMENT"
                              ? "Approve & Update Actual Odoo Record"
                              : "Approve Exception"}
                        </button>
                        <button
                          type="button"
                          className="btn btn-danger"
                          disabled={submitting}
                          onClick={() => handleDecision("reject")}
                        >
                          <XCircle size={16} />
                          Reject Exception
                        </button>
                      </div>
                    </div>
                  ) : (
                    <div className="alert alert-info">
                      Read-only view. Only an assigned <strong>Sales Manager</strong> can approve or reject pending
                      exceptions.
                    </div>
                  )
                ) : (
                  <div className="alert alert-info">
                    <div>
                      <strong>Decision Recorded ({detail.exception.approval_status}):</strong>{" "}
                      {detail.exception.manager_comment || "—"}
                    </div>
                  </div>
                )}
              </>
            )}
          </section>
        </div>
      )}
    </div>
  );
};
