import React, { useCallback, useEffect, useState } from "react";
import { ChevronDown, ChevronRight, RefreshCw, Search, ShieldCheck, ShieldX } from "lucide-react";
import { api, ApiError, formatDateTime } from "../api/client";
import { EmptyState, ErrorBanner, LoadingState } from "../components/FeedbackStates";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import type { AuditEventRecord, AuditVerifyResponse } from "../types/api";

export const AuditPage: React.FC = () => {
  const { hasPermission } = useAuth();
  const canReadAudit = hasPermission("audit:read");

  const [events, setEvents] = useState<AuditEventRecord[]>([]);
  const [verifyResult, setVerifyResult] = useState<AuditVerifyResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [verifying, setVerifying] = useState(false);
  const [error, setError] = useState<string | null>(null);
  const [expandedId, setExpandedId] = useState<string | null>(null);

  // Filters
  const [eventType, setEventType] = useState("");
  const [actorId, setActorId] = useState("");
  const [retailerId, setRetailerId] = useState("");
  const [transactionId, setTransactionId] = useState("");
  const [startDate, setStartDate] = useState("");
  const [endDate, setEndDate] = useState("");

  const loadEvents = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const res = await api.audit.events({
        event_type: eventType.trim() || undefined,
        actor_id: actorId.trim() || undefined,
        retailer_id: retailerId.trim() || undefined,
        transaction_id: transactionId.trim() || undefined,
        start_time: startDate ? new Date(startDate).toISOString() : undefined,
        end_time: endDate ? new Date(`${endDate}T23:59:59Z`).toISOString() : undefined,
        limit: 150,
      });
      setEvents(res.events);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load compliance audit events.");
    } finally {
      setLoading(false);
    }
  }, [actorId, endDate, eventType, retailerId, startDate, transactionId]);

  useEffect(() => {
    if (canReadAudit) loadEvents();
  }, [canReadAudit, loadEvents]);

  if (!canReadAudit) {
    return (
      <div className="card">
        <ErrorBanner message="Audit access (audit:read — AUDITOR or DISTRIBUTOR_ADMIN) is required to view compliance logs." />
      </div>
    );
  }

  const handleVerifyChain = async () => {
    setVerifying(true);
    setError(null);
    try {
      const res = await api.audit.verify(250);
      setVerifyResult(res);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to verify SHA-256 hash chain.");
    } finally {
      setVerifying(false);
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h2 className="page-title">BigQuery Compliance Audit Explorer</h2>
          <p className="page-description">
            Immutable SHA-256 hash-chained ledger of agent sessions, tool calls, commits, approvals, and failures
          </p>
        </div>
        <div className="row-gap">
          <button
            type="button"
            className="btn btn-primary"
            onClick={handleVerifyChain}
            disabled={verifying}
          >
            <ShieldCheck size={16} />
            {verifying ? "Verifying Chain..." : "Verify SHA-256 Hash Chain"}
          </button>
          <button type="button" className="btn btn-secondary" onClick={loadEvents} disabled={loading}>
            <RefreshCw size={15} />
            Refresh
          </button>
        </div>
      </div>

      {verifyResult && (
        <div className={`alert ${verifyResult.intact ? "alert-success" : "alert-error"}`} role="status">
          {verifyResult.intact ? (
            <ShieldCheck size={18} style={{ flexShrink: 0, marginTop: 2 }} />
          ) : (
            <ShieldX size={18} style={{ flexShrink: 0, marginTop: 2 }} />
          )}
          <div>
            <strong>
              Hash Chain Integrity: {verifyResult.intact ? "INTACT (Verified)" : "TAMPERING DETECTED"}
            </strong>{" "}
            — Checked {verifyResult.checked_count} of {verifyResult.total_events} audit event(s).
            {verifyResult.broken_event_ids.length > 0 && (
              <div className="mono">Broken IDs: {verifyResult.broken_event_ids.join(", ")}</div>
            )}
          </div>
        </div>
      )}

      {/* Multi-field Filter Bar */}
      <form
        className="card stack-sm"
        onSubmit={(e) => {
          e.preventDefault();
          loadEvents();
        }}
      >
        <div className="form-row">
          <input
            aria-label="Filter by event type"
            className="form-input"
            placeholder="Event type (e.g. TRANSACTION_COMMITTED, HITL_APPROVED, AGENT_TOOL_CALL)"
            value={eventType}
            onChange={(e) => setEventType(e.target.value)}
          />
          <input
            aria-label="Filter by actor ID"
            className="form-input"
            placeholder="Actor ID (e.g. usr_...)"
            value={actorId}
            onChange={(e) => setActorId(e.target.value)}
          />
        </div>
        <div className="form-row">
          <input
            aria-label="Filter by retailer ID"
            className="form-input"
            placeholder="Retailer code (e.g. KV-RET-001)"
            value={retailerId}
            onChange={(e) => setRetailerId(e.target.value)}
          />
          <input
            aria-label="Filter by transaction ID"
            className="form-input"
            placeholder="Transaction ID (e.g. txn_...)"
            value={transactionId}
            onChange={(e) => setTransactionId(e.target.value)}
          />
        </div>
        <div className="row-gap">
          <input
            type="date"
            aria-label="Start date"
            className="form-input"
            style={{ width: "auto" }}
            value={startDate}
            onChange={(e) => setStartDate(e.target.value)}
          />
          <input
            type="date"
            aria-label="End date"
            className="form-input"
            style={{ width: "auto" }}
            value={endDate}
            onChange={(e) => setEndDate(e.target.value)}
          />
          <button type="submit" className="btn btn-primary btn-sm">
            <Search size={14} />
            Apply Filters
          </button>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            onClick={() => {
              setEventType("");
              setActorId("");
              setRetailerId("");
              setTransactionId("");
              setStartDate("");
              setEndDate("");
            }}
          >
            Clear
          </button>
        </div>
      </form>

      {error && <ErrorBanner message={error} onRetry={loadEvents} />}

      {loading ? (
        <LoadingState message="Querying BigQuery compliance audit events..." />
      ) : events.length === 0 ? (
        <div className="card">
          <EmptyState title="No audit events found" description="Adjust your filters or check back after activity occurs." />
        </div>
      ) : (
        <section className="card">
          <div className="card-header">
            <h3 className="card-title">Audit Events ({events.length})</h3>
          </div>
          <div className="table-wrap">
            <table className="data-table">
              <thead>
                <tr>
                  <th />
                  <th>Timestamp</th>
                  <th>Event Type</th>
                  <th>Actor</th>
                  <th>Tool / Target</th>
                  <th>Result</th>
                  <th>SHA-256 Hash</th>
                </tr>
              </thead>
              <tbody>
                {events.map((ev) => {
                  const open = expandedId === ev.id;
                  return (
                    <React.Fragment key={ev.id}>
                      <tr>
                        <td>
                          <button
                            type="button"
                            className="btn btn-ghost btn-sm"
                            aria-label={`Inspect ${ev.id}`}
                            onClick={() => setExpandedId(open ? null : ev.id)}
                          >
                            {open ? <ChevronDown size={15} /> : <ChevronRight size={15} />}
                          </button>
                        </td>
                        <td style={{ fontSize: "0.8rem", whiteSpace: "nowrap" }}>{formatDateTime(ev.timestamp)}</td>
                        <td className="mono" style={{ fontWeight: 700 }}>
                          {ev.event_type}
                        </td>
                        <td>
                          <span className="badge badge-neutral">{ev.actor_type}</span>
                          <div className="mono" style={{ color: "var(--color-text-muted)", fontSize: "0.75rem" }}>
                            {ev.actor_id}
                          </div>
                        </td>
                        <td className="mono" style={{ fontSize: "0.78rem" }}>
                          {ev.tool_name && <div>tool: {ev.tool_name}</div>}
                          {ev.retailer_id && <div>ret: {ev.retailer_id}</div>}
                          {ev.transaction_id && <div>txn: {ev.transaction_id}</div>}
                        </td>
                        <td>
                          <StatusBadge
                            value={
                              ev.result_status === "SUCCESS" || ev.result_status === "ALLOWED"
                                ? "COMPLETED"
                                : ev.result_status === "FAILED" || ev.result_status === "DENIED" || ev.result_status === "BLOCKED"
                                  ? "FAILED"
                                  : "AWAITING_CONFIRMATION"
                            }
                            label={ev.result_status}
                          />
                        </td>
                        <td className="mono" style={{ fontSize: "0.74rem", color: "var(--color-text-muted)" }}>
                          {ev.event_hash ? `${ev.event_hash.slice(0, 14)}…` : "—"}
                        </td>
                      </tr>
                      {open && (
                        <tr>
                          <td colSpan={7} style={{ background: "var(--color-surface-subtle)" }}>
                            <div className="grid-2">
                              <div>
                                <strong style={{ fontSize: "0.8rem" }}>Request Metadata (Redacted)</strong>
                                <pre className="json-pre">{JSON.stringify(ev.request_metadata, null, 2)}</pre>
                              </div>
                              <div>
                                <strong style={{ fontSize: "0.8rem" }}>Response Metadata &amp; Chain</strong>
                                <pre className="json-pre">
                                  {JSON.stringify(
                                    {
                                      response_metadata: ev.response_metadata,
                                      previous_hash: ev.previous_hash,
                                      event_hash: ev.event_hash,
                                    },
                                    null,
                                    2
                                  )}
                                </pre>
                              </div>
                            </div>
                          </td>
                        </tr>
                      )}
                    </React.Fragment>
                  );
                })}
              </tbody>
            </table>
          </div>
        </section>
      )}
    </div>
  );
};
