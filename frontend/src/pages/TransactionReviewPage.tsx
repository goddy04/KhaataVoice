import React, { useCallback, useEffect, useState } from "react";
import { Link, useParams } from "react-router-dom";
import {
  AlertTriangle,
  ArrowLeft,
  CheckCircle2,
  Edit3,
  Lock,
  Send,
  ShieldCheck,
} from "lucide-react";
import { api, ApiError, formatDateTime, formatINR } from "../api/client";
import { ErrorBanner, LoadingState, SuccessBanner } from "../components/FeedbackStates";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import type {
  ERPLedgerSnapshot,
  ERPPostingResult,
  PolicyValidationResult,
  ReturnType,
  TransactionConfirmation,
  TransactionRecord,
} from "../types/api";

const LOCKED_STATUSES = new Set(["COMMITTING", "COMPLETED", "CANCELLED"]);

export const TransactionReviewPage: React.FC = () => {
  const { transactionId = "" } = useParams();
  const { user, hasPermission } = useAuth();

  const [txn, setTxn] = useState<TransactionRecord | null>(null);
  const [confirmations, setConfirmations] = useState<TransactionConfirmation[]>([]);
  const [ledger, setLedger] = useState<ERPLedgerSnapshot | null>(null);
  const [validation, setValidation] = useState<PolicyValidationResult | null>(null);
  const [erpResult, setErpResult] = useState<ERPPostingResult | null>(null);

  const [loading, setLoading] = useState(true);
  const [busyAction, setBusyAction] = useState<string | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  // Pre-commit inline edit state
  const [editing, setEditing] = useState(false);
  const [editCash, setEditCash] = useState("");
  const [editReturn, setEditReturn] = useState("");
  const [editReturnType, setEditReturnType] = useState<ReturnType>("none");
  const [editNotes, setEditNotes] = useState("");

  // Confirmation & HITL inputs
  const [confirmationText, setConfirmationText] = useState("");
  const [escalationReason, setEscalationReason] = useState("");

  // Post-commit manager amendment request state (does NOT allow direct editing!)
  const [showAmendForm, setShowAmendForm] = useState(false);
  const [amendCash, setAmendCash] = useState("");
  const [amendReturn, setAmendReturn] = useState("");
  const [amendReturnType, setAmendReturnType] = useState<ReturnType>("none");
  const [amendReason, setAmendReason] = useState("");

  const loadDetail = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const detail = await api.transactions.get(transactionId);
      setTxn(detail.transaction);
      setConfirmations(detail.confirmations);
      setEditCash(detail.transaction.cash_received);
      setEditReturn(detail.transaction.return_amount);
      setEditReturnType(detail.transaction.return_type);
      setEditNotes(detail.transaction.notes || "");
      setAmendCash(detail.transaction.cash_received);
      setAmendReturn(detail.transaction.return_amount);
      setAmendReturnType(detail.transaction.return_type);

      const isSalesOrder =
        detail.transaction.transaction_type === "SALES_ORDER" &&
        Boolean(detail.transaction.order_items && detail.transaction.order_items.length > 0);
      const orderSummaryText = isSalesOrder
        ? `Sales Order ${formatINR(detail.transaction.order_total || 0)} (${(detail.transaction.order_items || [])
            .map((i) => `${i.quantity} ${i.uom} ${i.product_name}`)
            .join(", ")})`
        : `Cash ${formatINR(detail.transaction.cash_received)}` +
          (Number(detail.transaction.return_amount) > 0
            ? `, Return ${formatINR(detail.transaction.return_amount)} (${detail.transaction.return_type.replace(/_/g, " ")})`
            : "");

      try {
        const snap = await api.retailers.ledger(detail.transaction.retailer_id);
        setLedger(snap);
        setConfirmationText(
          `Confirmed ${snap.retailer.name} (${snap.retailer.id}): ${orderSummaryText} [v${detail.transaction.transaction_version}]`
        );
      } catch {
        setConfirmationText(
          `Confirmed ${detail.transaction.retailer_id}: ${orderSummaryText} [v${detail.transaction.transaction_version}]`
        );
      }
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load transaction details.");
    } finally {
      setLoading(false);
    }
  }, [transactionId]);

  useEffect(() => {
    loadDetail();
  }, [loadDetail]);

  const isLocked = txn ? LOCKED_STATUSES.has(txn.transaction_status) : true;
  const isOwner = txn && user ? txn.representative_id === user.id : false;
  const canEdit = Boolean(isOwner && !isLocked && hasPermission("transaction:update:own"));
  const canValidate = Boolean(isOwner && !isLocked && hasPermission("transaction:validate:own"));
  const canConfirm = Boolean(isOwner && !isLocked && hasPermission("transaction:confirm:own"));
  const canCommit = Boolean(isOwner && !isLocked && hasPermission("transaction:commit:own"));

  const activeConfirmation = confirmations.find(
    (c) =>
      txn &&
      c.id === txn.confirmation_id &&
      c.confirmation_status === "CONFIRMED" &&
      c.transaction_version === txn.transaction_version
  );

  const handleSaveEdit = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!txn) return;
    setBusyAction("edit");
    setError(null);
    setSuccessMsg(null);
    try {
      const res = await api.transactions.update(txn.id, {
        cash_received: Number(editCash || 0).toFixed(2),
        return_amount: Number(editReturn || 0).toFixed(2),
        return_type: Number(editReturn || 0) > 0 ? editReturnType : "none",
        notes: editNotes.trim() || undefined,
      });
      setTxn(res.transaction);
      setValidation(null);
      setEditing(false);
      setSuccessMsg(
        `Draft updated to version v${res.transaction.transaction_version}.` +
          (res.invalidated_confirmations > 0
            ? ` ${res.invalidated_confirmations} prior confirmation(s) invalidated — fresh validation & confirmation required.`
            : " Re-run policy validation before confirming.")
      );
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update transaction.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleValidate = async () => {
    if (!txn) return;
    setBusyAction("validate");
    setError(null);
    setSuccessMsg(null);
    try {
      const res = await api.transactions.validate(txn.id);
      setTxn(res.transaction);
      setValidation(res.validation);
      setSuccessMsg(`Policy validation complete: ${res.validation.decision}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Policy validation failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleConfirm = async () => {
    if (!txn) return;
    setBusyAction("confirm");
    setError(null);
    setSuccessMsg(null);
    try {
      const res = await api.transactions.confirm(txn.id, {
        confirmation_text: confirmationText.trim(),
        expected_version: txn.transaction_version,
      });
      setTxn(res.transaction);
      setConfirmations((prev) => [res.confirmation, ...prev]);
      setSuccessMsg(`Explicit confirmation recorded (${res.confirmation.id}) for version v${txn.transaction_version}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Confirmation failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleCommit = async () => {
    if (!txn || !txn.confirmation_id) return;
    setBusyAction("commit");
    setError(null);
    setSuccessMsg(null);
    try {
      const res = await api.transactions.commit(txn.id, {
        confirmation_id: txn.confirmation_id,
        idempotency_key: txn.idempotency_key,
      });
      setTxn(res.transaction);
      setErpResult(res.erp_result);
      setSuccessMsg(
        `Committed to live Odoo ERP! Document: ${res.erp_result.erp_document_number || res.erp_result.erp_transaction_id}.`
      );
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "ERP commit failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleEscalate = async () => {
    if (!txn) return;
    if (!activeConfirmation) {
      setError(`Confirm Version v${txn.transaction_version} before escalating to a Sales Manager.`);
      return;
    }
    setBusyAction("escalate");
    setError(null);
    setSuccessMsg(null);
    try {
      const exc = await api.approvals.escalate({
        transaction_id: txn.id,
        confirmation_id: activeConfirmation.id,
        policy_violation: validation?.violated_policies[0]?.policy_id,
        reason: escalationReason.trim() || validation?.explanation || "Requires Sales Manager approval",
      });
      setSuccessMsg(`Escalated to Sales Manager (${exc.id}). Approval notification sent.`);
      await loadDetail();
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "HITL escalation failed.");
    } finally {
      setBusyAction(null);
    }
  };

  const handleRequestAmendment = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!txn) return;
    if (amendReason.trim().length < 3) {
      setError("Please enter a reason (at least 3 characters) for your Sales Manager.");
      return;
    }
    setBusyAction("amend");
    setError(null);
    setSuccessMsg(null);
    try {
      const exc = await api.approvals.requestAmendment({
        transaction_id: txn.id,
        proposed_cash_received: Number(amendCash || 0).toFixed(2),
        proposed_return_amount: Number(amendReturn || 0).toFixed(2),
        proposed_return_type: Number(amendReturn || 0) > 0 ? amendReturnType : "none",
        reason: amendReason.trim(),
      });
      setShowAmendForm(false);
      setAmendReason("");
      setSuccessMsg(
        `Post-commit correction request (${exc.id}) sent to your Sales Manager. The committed Odoo record will only be updated once approved.`
      );
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to submit amendment request.");
    } finally {
      setBusyAction(null);
    }
  };

  return (
    <div className="stack-md">
      <div className="row-between">
        <Link to="/transactions" className="btn btn-secondary btn-sm">
          <ArrowLeft size={14} />
          Back to Transactions
        </Link>
        {txn && <StatusBadge value={txn.transaction_status} />}
      </div>

      {error && <ErrorBanner message={error} />}
      {successMsg && <SuccessBanner message={successMsg} />}

      {loading ? (
        <LoadingState message="Loading transaction details and live Odoo ledger..." />
      ) : !txn ? null : (
        <>
          {/* Post-Commit Immutability Banner + Manager-Approved Correction Request */}
          {txn.transaction_status === "COMPLETED" && (
            <div className="stack-sm">
              <div className="alert alert-success" role="status">
                <Lock size={18} style={{ flexShrink: 0, marginTop: 2 }} />
                <div style={{ flex: 1 }}>
                  <strong>Committed &amp; Immutable in Live Odoo ERP.</strong> Document reference:{" "}
                  <span className="mono">{txn.external_erp_transaction_id}</span> · Committed at{" "}
                  {formatDateTime(txn.committed_at)}. Direct edits are permanently locked.
                </div>
                {isOwner && hasPermission("transaction:update:own") && (
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => setShowAmendForm((v) => !v)}
                  >
                    {showAmendForm ? "Close Correction Request" : "Request Manager Correction"}
                  </button>
                )}
              </div>

              {showAmendForm && (
                <form onSubmit={handleRequestAmendment} className="card form-stack">
                  <h3 className="card-title">Request Manager-Approved Post-Commit Amendment (HITL)</h3>
                  <p className="card-subtitle">
                    Submits a correction request to your Sales Manager. Upon approval, the exact Odoo payment/credit note
                    and this transaction row are updated in-place with a full BigQuery audit trail.
                  </p>
                  <div className="form-row">
                    <div className="form-field">
                      <label htmlFor="amend-cash" className="form-label">Corrected Cash Received (INR)</label>
                      <input
                        id="amend-cash"
                        type="number"
                        min="0"
                        step="0.01"
                        className="form-input"
                        value={amendCash}
                        onChange={(e) => setAmendCash(e.target.value)}
                      />
                    </div>
                    <div className="form-field">
                      <label htmlFor="amend-return" className="form-label">Corrected Return Amount (INR)</label>
                      <input
                        id="amend-return"
                        type="number"
                        min="0"
                        step="0.01"
                        className="form-input"
                        value={amendReturn}
                        onChange={(e) => setAmendReturn(e.target.value)}
                      />
                    </div>
                  </div>
                  <div className="form-row">
                    <div className="form-field">
                      <label htmlFor="amend-return-type" className="form-label">Corrected Return Category</label>
                      <select
                        id="amend-return-type"
                        className="form-select"
                        value={amendReturnType}
                        onChange={(e) => setAmendReturnType(e.target.value as ReturnType)}
                      >
                        <option value="none">None</option>
                        <option value="product_return">Product Return</option>
                        <option value="damaged_goods">Damaged Goods</option>
                      </select>
                    </div>
                    <div className="form-field">
                      <label htmlFor="amend-reason" className="form-label">Reason for Correction (Required)</label>
                      <input
                        id="amend-reason"
                        className="form-input"
                        placeholder="e.g. Entered ₹20,000 by mistake; actual cash collected was ₹2,000"
                        value={amendReason}
                        onChange={(e) => setAmendReason(e.target.value)}
                        required
                      />
                    </div>
                  </div>
                  <div>
                    <button type="submit" className="btn btn-warning btn-sm" disabled={busyAction === "amend"}>
                      {busyAction === "amend" ? "Submitting..." : "Submit Correction Request to Sales Manager"}
                    </button>
                  </div>
                </form>
              )}
            </div>
          )}

          {erpResult && (
            <div className="alert alert-info">
              <CheckCircle2 size={18} style={{ flexShrink: 0, marginTop: 2 }} />
              <div>
                ERP Response ({erpResult.integration_mode}): <strong>{erpResult.erp_document_number}</strong> · Updated
                Retailer Balance: <strong>{formatINR(erpResult.updated_outstanding_balance)}</strong>
              </div>
            </div>
          )}

          <div className="grid-2">
            {/* Transaction Details & Pre-Commit Edit */}
            <section className="card stack-md">
              <div className="row-between">
                <div>
                  <h2 className="card-title">Transaction Details</h2>
                  <div className="mono" style={{ color: "var(--color-text-muted)", marginTop: 2 }}>
                    {txn.id} · Version v{txn.transaction_version}
                  </div>
                </div>
                {canEdit && !editing && (
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={() => setEditing(true)}
                  >
                    <Edit3 size={14} />
                    Edit Before Commit
                  </button>
                )}
              </div>

              {editing ? (
                <form onSubmit={handleSaveEdit} className="form-stack">
                  <div className="alert alert-warning">
                    Editing amounts bumps the transaction version and automatically invalidates any prior confirmation.
                  </div>
                  <div className="form-row">
                    <div className="form-field">
                      <label htmlFor="edit-cash" className="form-label">
                        Cash Received (INR)
                      </label>
                      <input
                        id="edit-cash"
                        type="number"
                        min="0"
                        step="0.01"
                        className="form-input"
                        value={editCash}
                        onChange={(e) => setEditCash(e.target.value)}
                      />
                    </div>
                    <div className="form-field">
                      <label htmlFor="edit-return" className="form-label">
                        Return Amount (INR)
                      </label>
                      <input
                        id="edit-return"
                        type="number"
                        min="0"
                        step="0.01"
                        className="form-input"
                        value={editReturn}
                        onChange={(e) => setEditReturn(e.target.value)}
                      />
                    </div>
                  </div>
                  <div className="form-field">
                    <label htmlFor="edit-return-type" className="form-label">
                      Return Type
                    </label>
                    <select
                      id="edit-return-type"
                      className="form-select"
                      value={editReturnType}
                      onChange={(e) => setEditReturnType(e.target.value as ReturnType)}
                    >
                      <option value="none">None</option>
                      <option value="product_return">Product Return</option>
                      <option value="damaged_goods">Damaged Goods</option>
                    </select>
                  </div>
                  <div className="form-field">
                    <label htmlFor="edit-notes" className="form-label">
                      Reason / Notes (Synced to Odoo Memo)
                    </label>
                    <input
                      id="edit-notes"
                      type="text"
                      className="form-input"
                      value={editNotes}
                      onChange={(e) => setEditNotes(e.target.value)}
                    />
                  </div>
                  <div className="row-gap">
                    <button type="submit" className="btn btn-primary btn-sm" disabled={busyAction === "edit"}>
                      {busyAction === "edit" ? "Saving..." : "Save Correction"}
                    </button>
                    <button
                      type="button"
                      className="btn btn-secondary btn-sm"
                      onClick={() => setEditing(false)}
                    >
                      Cancel
                    </button>
                  </div>
                </form>
              ) : (
                <div className="stack-sm" style={{ fontSize: "0.92rem" }}>
                  <div className="row-between">
                    <span style={{ color: "var(--color-text-secondary)" }}>Retailer</span>
                    <Link to={`/retailers/${encodeURIComponent(txn.retailer_id)}`} style={{ fontWeight: 700 }}>
                      {ledger?.retailer.name ? `${ledger.retailer.name} (${txn.retailer_id})` : txn.retailer_id}
                    </Link>
                  </div>
                  <div className="row-between">
                    <span style={{ color: "var(--color-text-secondary)" }}>Transaction Type</span>
                    <strong>{txn.transaction_type.replace(/_/g, " ")}</strong>
                  </div>
                  {txn.transaction_type === "SALES_ORDER" && txn.order_items && txn.order_items.length > 0 ? (
                    <>
                      <div className="row-between">
                        <span style={{ color: "var(--color-text-secondary)" }}>Sales Order Total</span>
                        <strong style={{ fontSize: "1.08rem" }}>{formatINR(txn.order_total || 0)}</strong>
                      </div>
                      <div className="table-wrap" style={{ marginTop: 4 }}>
                        <table className="data-table">
                          <thead>
                            <tr>
                              <th>Product</th>
                              <th>SKU</th>
                              <th>Qty</th>
                              <th>Unit Price</th>
                              <th>Subtotal</th>
                            </tr>
                          </thead>
                          <tbody>
                            {txn.order_items.map((item, idx) => (
                              <tr key={`${item.product_id}-${idx}`}>
                                <td><strong>{item.product_name}</strong></td>
                                <td className="mono">{item.sku || `#${item.product_id}`}</td>
                                <td>{item.quantity} {item.uom}</td>
                                <td>{formatINR(item.unit_price)}</td>
                                <td><strong>{formatINR(item.subtotal)}</strong></td>
                              </tr>
                            ))}
                          </tbody>
                        </table>
                      </div>
                    </>
                  ) : (
                    <>
                      <div className="row-between">
                        <span style={{ color: "var(--color-text-secondary)" }}>Cash Received</span>
                        <strong style={{ fontSize: "1.05rem" }}>{formatINR(txn.cash_received)}</strong>
                      </div>
                      <div className="row-between">
                        <span style={{ color: "var(--color-text-secondary)" }}>Return Amount</span>
                        <strong>
                          {formatINR(txn.return_amount)} ({txn.return_type.replace(/_/g, " ")})
                        </strong>
                      </div>
                    </>
                  )}
                  <div className="row-between">
                    <span style={{ color: "var(--color-text-secondary)" }}>Idempotency Key</span>
                    <span className="mono">{txn.idempotency_key}</span>
                  </div>
                  <div className="row-between">
                    <span style={{ color: "var(--color-text-secondary)" }}>ERP Document ID</span>
                    <span className="mono">{txn.external_erp_transaction_id || "Not committed yet"}</span>
                  </div>
                  <div className="row-between">
                    <span style={{ color: "var(--color-text-secondary)" }}>Reason / Notes</span>
                    <span style={{ textAlign: "right", maxWidth: "65%" }}>
                      {txn.notes || <em style={{ color: "var(--color-text-muted)" }}>No reason recorded</em>}
                    </span>
                  </div>
                </div>
              )}
            </section>

            {/* Live Retailer Ledger Context */}
            <section className="card stack-sm">
              <div className="row-between">
                <h2 className="card-title">Live Odoo Ledger Context</h2>
                {ledger && <StatusBadge value={ledger.account_status} />}
              </div>
              {ledger ? (
                <>
                  <div className="row-between">
                    <span style={{ color: "var(--color-text-secondary)" }}>Current Outstanding</span>
                    <strong>{formatINR(ledger.outstanding_balance)}</strong>
                  </div>
                  <div className="row-between">
                    <span style={{ color: "var(--color-text-secondary)" }}>Credit Limit</span>
                    <span>{formatINR(ledger.credit_limit)}</span>
                  </div>
                  <div className="row-between">
                    <span style={{ color: "var(--color-text-secondary)" }}>Available Credit</span>
                    <span>{formatINR(ledger.available_credit)}</span>
                  </div>
                  <div className="row-between">
                    <span style={{ color: "var(--color-text-secondary)" }}>Integration Mode</span>
                    <StatusBadge value={ledger.integration_mode} />
                  </div>
                </>
              ) : (
                <div style={{ color: "var(--color-text-muted)" }}>Live ledger unavailable.</div>
              )}

              {validation && (
                <div
                  className={`alert ${
                    validation.decision === "ALLOWED"
                      ? "alert-success"
                      : validation.decision === "REQUIRES_APPROVAL"
                        ? "alert-warning"
                        : "alert-error"
                  }`}
                  style={{ marginTop: 10 }}
                >
                  <div>
                    <div style={{ fontWeight: 700 }}>Policy Decision: {validation.decision}</div>
                    <div>{validation.explanation}</div>
                    {validation.violated_policies.length > 0 && (
                      <ul style={{ margin: "6px 0 0", paddingLeft: 18 }}>
                        {validation.violated_policies.map((v) => (
                          <li key={v.policy_id}>
                            <strong>{v.policy_name}:</strong> {v.message}
                          </li>
                        ))}
                      </ul>
                    )}
                  </div>
                </div>
              )}
            </section>
          </div>

          {/* Guarded Lifecycle Actions (READ -> VALIDATE -> CONFIRM -> COMMIT / ESCALATE) */}
          {!isLocked && isOwner && (
            <section className="card stack-md">
              <h3 className="card-title">Governed Transaction Workflow</h3>

              <div className="row-gap">
                {canValidate && (
                  <button
                    type="button"
                    className="btn btn-secondary"
                    onClick={handleValidate}
                    disabled={busyAction !== null}
                  >
                    <ShieldCheck size={16} />
                    {busyAction === "validate" ? "Validating..." : "1. Run Live Policy Check"}
                  </button>
                )}

                {canCommit && (
                  <button
                    type="button"
                    className="btn btn-primary"
                    onClick={handleCommit}
                    disabled={
                      busyAction !== null ||
                      !activeConfirmation ||
                      txn.transaction_status === "AWAITING_MANAGER_APPROVAL" ||
                      txn.transaction_status === "REJECTED"
                    }
                    title={
                      !activeConfirmation
                        ? "Record an active confirmation for the current version before committing"
                        : undefined
                    }
                  >
                    <Send size={16} />
                    {busyAction === "commit" ? "Committing to Odoo..." : "3. Commit to Live Odoo ERP"}
                  </button>
                )}
              </div>

              {/* Step 2: Explicit Read-Back Confirmation */}
              {canConfirm && txn.policy_validation_id && txn.transaction_status !== "REJECTED" && (
                <div
                  style={{
                    border: "1px solid var(--color-border)",
                    borderRadius: "var(--radius-md)",
                    padding: 14,
                    background: "var(--color-surface-subtle)",
                  }}
                  className="stack-sm"
                >
                  <div className="row-between">
                    <strong>2. Explicit Confirmation (Version v{txn.transaction_version})</strong>
                    {activeConfirmation ? (
                      <StatusBadge value="CONFIRMED" label={`Confirmed (${activeConfirmation.id})`} />
                    ) : (
                      <StatusBadge value="PENDING" label="Confirmation Required" />
                    )}
                  </div>
                  <textarea
                    aria-label="Confirmation read-back summary"
                    rows={2}
                    className="form-textarea"
                    value={confirmationText}
                    onChange={(e) => setConfirmationText(e.target.value)}
                  />
                  <div>
                    <button
                      type="button"
                      className="btn btn-primary btn-sm"
                      onClick={handleConfirm}
                      disabled={busyAction !== null || confirmationText.trim().length < 3}
                    >
                      <CheckCircle2 size={15} />
                      {busyAction === "confirm" ? "Recording..." : `Confirm Version v${txn.transaction_version}`}
                    </button>
                  </div>
                </div>
              )}

              {/* HITL Escalation Box when policy requires approval */}
              {(txn.transaction_status === "AWAITING_MANAGER_APPROVAL" ||
                validation?.decision === "REQUIRES_APPROVAL") && (
                <div
                  style={{
                    border: "1px solid #fde68a",
                    borderRadius: "var(--radius-md)",
                    padding: 14,
                    background: "#fffbeb",
                  }}
                  className="stack-sm"
                >
                  <div className="row-gap" style={{ color: "var(--color-warning)", fontWeight: 700 }}>
                    <AlertTriangle size={17} />
                    Policy Exception — Escalate to Sales Manager (HITL)
                  </div>
                  {!activeConfirmation && (
                    <div style={{ fontSize: "0.85rem", color: "#92400e" }}>
                      Confirm Version v{txn.transaction_version} above before escalating to Sales Manager.
                    </div>
                  )}
                  <input
                    type="text"
                    aria-label="Escalation reason"
                    className="form-input"
                    placeholder="Reason for Sales Manager review (optional)"
                    value={escalationReason}
                    onChange={(e) => setEscalationReason(e.target.value)}
                  />
                  <div>
                    <button
                      type="button"
                      className="btn btn-warning btn-sm"
                      onClick={handleEscalate}
                      disabled={busyAction !== null || !activeConfirmation}
                      title={
                        !activeConfirmation
                          ? `Record an active confirmation for v${txn.transaction_version} before escalating`
                          : undefined
                      }
                    >
                      {busyAction === "escalate" ? "Escalating..." : "Escalate for Manager Approval"}
                    </button>
                  </div>
                </div>
              )}
            </section>
          )}

          {/* Confirmation Audit History */}
          <section className="card">
            <h3 className="card-title" style={{ marginBottom: 12 }}>
              Confirmation History ({confirmations.length})
            </h3>
            {confirmations.length === 0 ? (
              <div style={{ color: "var(--color-text-muted)", fontSize: "0.88rem" }}>
                No confirmation recorded yet. Run policy validation and confirm read-back before committing.
              </div>
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Confirmation ID</th>
                      <th>Version</th>
                      <th>Status</th>
                      <th>Read-Back Summary</th>
                      <th>Timestamp</th>
                    </tr>
                  </thead>
                  <tbody>
                    {confirmations.map((c) => (
                      <tr key={c.id}>
                        <td className="mono">{c.id}</td>
                        <td>v{c.transaction_version}</td>
                        <td>
                          <StatusBadge value={c.confirmation_status} />
                        </td>
                        <td>{c.confirmation_text}</td>
                        <td style={{ fontSize: "0.8rem", color: "var(--color-text-muted)" }}>
                          {formatDateTime(c.confirmed_at || c.created_at)}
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
