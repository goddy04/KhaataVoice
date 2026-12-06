import React, { useEffect, useState } from "react";
import { Link, useNavigate, useSearchParams } from "react-router-dom";
import { ArrowLeft, Save } from "lucide-react";
import { api, ApiError, formatINR } from "../api/client";
import { ErrorBanner, LoadingState } from "../components/FeedbackStates";
import { StatusBadge } from "../components/StatusBadge";
import type { ERPRetailerSummary, ReturnType } from "../types/api";

export const NewTransactionPage: React.FC = () => {
  const [searchParams] = useSearchParams();
  const navigate = useNavigate();

  const [retailers, setRetailers] = useState<ERPRetailerSummary[]>([]);
  const [loadingRetailers, setLoadingRetailers] = useState(true);
  const [retailerId, setRetailerId] = useState(searchParams.get("retailer") || "");
  const [cashReceived, setCashReceived] = useState("0");
  const [returnAmount, setReturnAmount] = useState("0");
  const [returnType, setReturnType] = useState<ReturnType>("none");
  const [notes, setNotes] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    async function load() {
      try {
        const res = await api.retailers.list();
        if (!active) return;
        setRetailers(res.retailers);
        if (!retailerId && res.retailers.length > 0) {
          setRetailerId(res.retailers[0].id);
        }
      } catch (err) {
        if (active) {
          setError(err instanceof ApiError ? err.message : "Unable to load assigned retailers.");
        }
      } finally {
        if (active) setLoadingRetailers(false);
      }
    }
    load();
    return () => {
      active = false;
    };
  }, [retailerId]);

  const selectedRetailer = retailers.find((r) => r.id === retailerId) || null;

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    const cash = Number(cashReceived || 0);
    const ret = Number(returnAmount || 0);
    if (!retailerId) {
      setError("Please select a retailer.");
      return;
    }
    if (Number.isNaN(cash) || Number.isNaN(ret) || cash < 0 || ret < 0) {
      setError("Amounts must be valid non-negative numbers.");
      return;
    }
    if (cash <= 0 && ret <= 0) {
      setError("Enter a positive cash received amount and/or return amount.");
      return;
    }
    if (ret > 0 && returnType === "none") {
      setError("Please select a return type (Product Return or Damaged Goods) when return amount > 0.");
      return;
    }

    setSubmitting(true);
    try {
      const txn = await api.transactions.createDraft({
        retailer_id: retailerId,
        cash_received: cash.toFixed(2),
        return_amount: ret.toFixed(2),
        return_type: ret > 0 ? returnType : "none",
        notes: notes.trim() || undefined,
      });
      navigate(`/transactions/${encodeURIComponent(txn.id)}`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create draft transaction.");
    } finally {
      setSubmitting(false);
    }
  };

  return (
    <div className="stack-md">
      <div className="row-between">
        <Link to="/transactions" className="btn btn-secondary btn-sm">
          <ArrowLeft size={14} />
          Back to Transactions
        </Link>
      </div>

      <div className="page-header" style={{ marginBottom: 4 }}>
        <div>
          <h2 className="page-title">Create Transaction Draft</h2>
          <p className="page-description">
            Drafts are validated against live Odoo credit policies and require explicit confirmation before commit.
          </p>
        </div>
      </div>

      {error && <ErrorBanner message={error} />}

      {loadingRetailers ? (
        <LoadingState message="Loading assigned retailers from live Odoo ERP..." />
      ) : (
        <div className="grid-2">
          <form onSubmit={handleSubmit} className="card form-stack">
            <div className="form-field">
              <label htmlFor="txn-retailer" className="form-label">
                Retailer
              </label>
              <select
                id="txn-retailer"
                className="form-select"
                value={retailerId}
                onChange={(e) => setRetailerId(e.target.value)}
                required
              >
                {retailers.map((r) => (
                  <option key={r.id} value={r.id}>
                    {r.name} ({r.id}) — Bal {formatINR(r.outstanding_balance)} [{r.account_status}]
                  </option>
                ))}
              </select>
            </div>

            <div className="form-row">
              <div className="form-field">
                <label htmlFor="txn-cash" className="form-label">
                  Cash Received (INR)
                </label>
                <input
                  id="txn-cash"
                  type="number"
                  min="0"
                  step="0.01"
                  className="form-input"
                  value={cashReceived}
                  onChange={(e) => setCashReceived(e.target.value)}
                />
              </div>

              <div className="form-field">
                <label htmlFor="txn-return" className="form-label">
                  Return Amount (INR)
                </label>
                <input
                  id="txn-return"
                  type="number"
                  min="0"
                  step="0.01"
                  className="form-input"
                  value={returnAmount}
                  onChange={(e) => {
                    setReturnAmount(e.target.value);
                    if (Number(e.target.value) > 0 && returnType === "none") {
                      setReturnType("damaged_goods");
                    }
                  }}
                />
              </div>
            </div>

            <div className="form-field">
              <label htmlFor="txn-return-type" className="form-label">
                Return Category
              </label>
              <select
                id="txn-return-type"
                className="form-select"
                value={returnType}
                onChange={(e) => setReturnType(e.target.value as ReturnType)}
              >
                <option value="none">None</option>
                <option value="product_return">Product Return (Good Stock)</option>
                <option value="damaged_goods">Damaged Goods Return</option>
              </select>
            </div>

            <div className="form-field">
              <label htmlFor="txn-notes" className="form-label">
                Reason / Notes (Synced to Odoo Memo)
              </label>
              <textarea
                id="txn-notes"
                rows={3}
                className="form-textarea"
                placeholder="e.g. Partial settlement against overdue invoice + 2 damaged soap cartons"
                value={notes}
                onChange={(e) => setNotes(e.target.value)}
              />
            </div>

            <button type="submit" className="btn btn-primary" disabled={submitting}>
              <Save size={16} />
              {submitting ? "Creating Draft..." : "Create Draft & Proceed to Review"}
            </button>
          </form>

          {/* Live Odoo Retailer Context Card */}
          <div className="card stack-sm">
            <h3 className="card-title">Live Odoo Retailer Snapshot</h3>
            {selectedRetailer ? (
              <>
                <div className="row-between">
                  <strong>{selectedRetailer.name}</strong>
                  <StatusBadge value={selectedRetailer.account_status} />
                </div>
                <div className="mono" style={{ color: "var(--color-text-muted)" }}>
                  {selectedRetailer.id} · Odoo Partner #{selectedRetailer.odoo_partner_id}
                </div>
                <div className="row-between">
                  <span>Outstanding Balance</span>
                  <strong>{formatINR(selectedRetailer.outstanding_balance)}</strong>
                </div>
                <div className="row-between">
                  <span>Credit Limit</span>
                  <span>{formatINR(selectedRetailer.credit_limit)}</span>
                </div>
                <div className="row-between">
                  <span>Available Credit</span>
                  <span>{formatINR(selectedRetailer.available_credit)}</span>
                </div>
                {selectedRetailer.account_status === "CREDIT_HOLD" && (
                  <div className="alert alert-warning" style={{ marginTop: 8 }}>
                    This retailer is currently on <strong>CREDIT HOLD</strong> in Odoo. Policy validation may
                    require Sales Manager HITL approval before commit.
                  </div>
                )}
              </>
            ) : (
              <div style={{ color: "var(--color-text-muted)" }}>Select a retailer to view live balances.</div>
            )}
          </div>
        </div>
      )}
    </div>
  );
};
