import React, { useCallback, useEffect, useState } from "react";
import { Cloud, Info, RefreshCw } from "lucide-react";
import { api, ApiError, formatDateTime, formatINR } from "../api/client";
import { EmptyState, ErrorBanner, LoadingState } from "../components/FeedbackStates";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import type {
  AnalyticsAgentUsageResponse,
  AnalyticsOverviewResponse,
  AnalyticsTransactionsResponse,
  CloudTelemetryResponse,
  UnitEconomicsResponse,
} from "../types/api";

export const EconomicsPage: React.FC = () => {
  const { hasPermission } = useAuth();
  const canReadAnalytics = hasPermission("analytics:read:summary");

  const [overview, setOverview] = useState<AnalyticsOverviewResponse | null>(null);
  const [economics, setEconomics] = useState<UnitEconomicsResponse | null>(null);
  const [agentUsage, setAgentUsage] = useState<AnalyticsAgentUsageResponse | null>(null);
  const [txns, setTxns] = useState<AnalyticsTransactionsResponse | null>(null);
  const [cloudTel, setCloudTel] = useState<CloudTelemetryResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  const loadAnalytics = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [ov, ue, ag, tx, ct] = await Promise.all([
        api.analytics.overview(),
        api.analytics.unitEconomics("100,500,1000,5000"),
        api.analytics.agentUsage(),
        api.analytics.transactions(50),
        api.analytics.cloudTelemetry().catch(() => null),
      ]);
      setOverview(ov);
      setEconomics(ue);
      setAgentUsage(ag);
      setTxns(tx);
      setCloudTel(ct);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load unit economics analytics.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (canReadAnalytics) loadAnalytics();
  }, [canReadAnalytics, loadAnalytics]);

  if (!canReadAnalytics) {
    return (
      <div className="card">
        <ErrorBanner message="Analytics permissions (SALES_MANAGER, DISTRIBUTOR_ADMIN, or AUDITOR) are required to view unit economics." />
      </div>
    );
  }

  const perTxn = economics?.per_transaction_economics;
  const aiCostNum = Number(perTxn?.ai_cost_usd || 0);
  const infraCostNum = Number(perTxn?.infrastructure_cost_usd || 0);
  const humanCostNum = Number(perTxn?.human_handling_cost_usd || 0);
  const autoTotalNum = Math.max(Number(perTxn?.total_automated_cost_usd || 0), 0.000001);
  const manualTotalNum = Math.max(Number(perTxn?.manual_cost_per_txn_usd || 0), 0.000001);

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h2 className="page-title">Unit Economics &amp; Measured AI Usage</h2>
          <p className="page-description">
            Concrete per-transaction cost modeling backed by BigQuery (`khaatavoice_audit.transaction_usage_costs`)
          </p>
        </div>
        <div className="row-gap">
          {economics && (
            <StatusBadge
              value={economics.data_basis === "OBSERVED_BIGQUERY_RECORDS" ? "MEASURED" : "ESTIMATED"}
              label={`Basis: ${economics.data_basis.replace(/_/g, " ")}`}
            />
          )}
          <button type="button" className="btn btn-secondary" onClick={loadAnalytics} disabled={loading}>
            <RefreshCw size={15} />
            Refresh BigQuery
          </button>
        </div>
      </div>

      {error && <ErrorBanner message={error} onRetry={loadAnalytics} />}

      {loading ? (
        <LoadingState message="Computing live BigQuery unit economics & volume scaling..." />
      ) : !economics || !overview || !perTxn ? null : (
        <>
          {/* Unified Live Google Cloud Usage Summary (All Sessions vs Committed Txns vs BigQuery) */}
          {cloudTel && (
            <section className="card stack-md" style={{ borderColor: "var(--color-primary-soft)" }}>
              <div className="row-between">
                <div className="row-gap">
                  <Cloud size={19} color="var(--color-primary)" />
                  <div>
                    <h3 className="card-title">
                      Live Google Cloud Usage — <span className="mono">{cloudTel.google_cloud_project}</span>
                    </h3>
                    <p className="card-subtitle">
                      {cloudTel.pricing_mode === "LIVE_GCP_BILLING_CATALOG"
                        ? `Real GCP consumption priced live via Cloud Billing Catalog API · Synced ${formatDateTime(cloudTel.live_pricing_catalog?.fetched_at)}`
                        : "Real GCP consumption pulled automatically from Vertex AI & BigQuery Jobs API"}
                    </p>
                  </div>
                </div>
                <div className="row-gap">
                  <StatusBadge
                    value="MEASURED"
                    label={
                      cloudTel.pricing_mode === "LIVE_GCP_BILLING_CATALOG"
                        ? "LIVE GCP BILLING CATALOG"
                        : "AUTO-READ LIVE GCP"
                    }
                  />
                  <button
                    type="button"
                    className="btn btn-secondary btn-sm"
                    onClick={async () => {
                      const refreshed = await api.analytics.cloudTelemetry(true).catch(() => null);
                      if (refreshed) setCloudTel(refreshed);
                    }}
                  >
                    <RefreshCw size={13} />
                    Sync Live Rates
                  </button>
                </div>
              </div>

              <div className="kpi-grid" style={{ gridTemplateColumns: "repeat(auto-fit, minmax(220px, 1fr))" }}>
                <div className="kpi-card" style={{ background: "var(--color-surface-subtle)" }}>
                  <div className="kpi-label">All Voice Sessions (Total AI Bill)</div>
                  <div className="kpi-value" style={{ color: "var(--color-primary)" }}>
                    ₹{cloudTel.vertex_ai_live.total_measured_cost_inr}
                  </div>
                  <div className="kpi-sub">
                    <strong className="mono">${cloudTel.vertex_ai_live.total_measured_cost_usd} USD</strong> ·{" "}
                    {cloudTel.vertex_ai_live.sessions_with_telemetry} voice sessions ·{" "}
                    {cloudTel.vertex_ai_live.total_audio_minutes} min audio
                  </div>
                  <div style={{ fontSize: "0.74rem", color: "var(--color-text-muted)", marginTop: 4 }}>
                    Includes committed transactions + balance checks &amp; uncommitted chats
                  </div>
                </div>

                <div className="kpi-card" style={{ background: "var(--color-surface-subtle)" }}>
                  <div className="kpi-label">Committed Transactions AI Spend</div>
                  <div className="kpi-value">
                    ${agentUsage ? agentUsage.total_measured_ai_cost_usd : "0.000000"}
                  </div>
                  <div className="kpi-sub">
                    <strong className="mono">${perTxn.ai_cost_usd} / txn</strong> avg across{" "}
                    <strong>{economics.transactions_metered}</strong> metered txns
                  </div>
                  <div style={{ fontSize: "0.74rem", color: "var(--color-text-muted)", marginTop: 4 }}>
                    Real BigQuery total ÷ {economics.transactions_metered} txns = avg AI cost/txn below
                  </div>
                </div>

                <div className="kpi-card" style={{ background: "var(--color-surface-subtle)" }}>
                  <div className="kpi-label">BigQuery &amp; Firestore Usage</div>
                  <div className="kpi-value">${cloudTel.bigquery_live.estimated_query_cost_usd}</div>
                  <div className="kpi-sub">
                    <strong className="mono">{cloudTel.bigquery_live.total_mb_billed} MB</strong> billed (
                    {cloudTel.bigquery_live.recent_jobs_sampled} jobs)
                  </div>
                  <div style={{ fontSize: "0.74rem", color: "var(--color-text-muted)", marginTop: 4 }}>
                    Firestore: {cloudTel.firestore_operational.transactions_count} txns ·{" "}
                    {cloudTel.firestore_operational.sessions_count} sessions · {cloudTel.firestore_operational.users_count} users
                  </div>
                </div>
              </div>

              {/* Collapsible Live GCP Billing Catalog SKU Proof */}
              {cloudTel.live_pricing_catalog && Object.keys(cloudTel.live_pricing_catalog.skus || {}).length > 0 && (
                <details
                  style={{
                    border: "1px solid var(--color-border)",
                    borderRadius: "var(--radius-sm)",
                    padding: "8px 12px",
                    background: "var(--color-surface)",
                    fontSize: "0.78rem",
                  }}
                >
                  <summary style={{ cursor: "pointer", fontWeight: 600 }}>
                    View Active Live Google Cloud Billing Catalog SKUs ({Object.keys(cloudTel.live_pricing_catalog.skus).length} SKUs from cloudbilling.googleapis.com/v1)
                  </summary>
                  <div
                    style={{
                      display: "flex",
                      flexWrap: "wrap",
                      gap: "6px 14px",
                      color: "var(--color-text-secondary)",
                      marginTop: 8,
                    }}
                  >
                    {Object.entries(cloudTel.live_pricing_catalog.skus).map(([key, meta]) => (
                      <span key={key} className="mono">
                        <strong>{meta.sku_id}</strong> ({meta.description.replace(" - Predictions", "")}:{" "}
                        {meta.rate_usd_per_1m_tokens
                          ? `$${meta.rate_usd_per_1m_tokens}/1M`
                          : `$${meta.rate_usd_per_tib}/TiB`}
                        )
                      </span>
                    ))}
                  </div>
                </details>
              )}
            </section>
          )}

          {/* Primary Economic KPIs */}
          <div className="kpi-grid">
            <div className="kpi-card">
              <div className="kpi-label">Transactions Metered</div>
              <div className="kpi-value">{economics.transactions_metered}</div>
              <div className="kpi-sub">
                {overview.completed_transactions} completed · {overview.straight_through_rate_pct}% straight-through
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Automated Cost / Txn</div>
              <div className="kpi-value">₹{perTxn.total_automated_cost_inr}</div>
              <div className="kpi-sub">
                ${perTxn.total_automated_cost_usd} USD ·{" "}
                <StatusBadge value={perTxn.ai_cost_measurement_type} />
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Manual Baseline / Txn</div>
              <div className="kpi-value">₹{perTxn.manual_cost_per_txn_inr}</div>
              <div className="kpi-sub">
                ${perTxn.manual_cost_per_txn_usd} ({perTxn.manual_processing_minutes} min) ·{" "}
                <StatusBadge value="ESTIMATED" />
              </div>
            </div>
            <div className="kpi-card">
              <div className="kpi-label">Net Savings / Txn</div>
              <div className="kpi-value" style={{ color: "var(--color-success)" }}>
                ₹{perTxn.savings_per_txn_inr}
              </div>
              <div className="kpi-sub">
                {perTxn.cost_reduction_pct}% reduction · {perTxn.time_saved_minutes_per_txn} min saved
              </div>
            </div>
          </div>

          <div className="grid-2">
            {/* Per-Transaction Cost Breakdown Bars */}
            <section className="card stack-md">
              <div className="row-between">
                <div>
                  <h3 className="card-title">Cost Per Single Transaction (Avg)</h3>
                  <p className="card-subtitle">Real AI spend/txn + estimated infra &amp; HITL vs. paper-khaata baseline</p>
                </div>
                {perTxn.breakeven_monthly_transactions && (
                  <StatusBadge
                    value="ACTIVE"
                    label={`Break-Even: ${perTxn.breakeven_monthly_transactions} txns/mo`}
                  />
                )}
              </div>

              <div className="cost-bar-row">
                <div className="row-between" style={{ fontSize: "0.84rem" }}>
                  <span>
                    Vertex AI Gemini Live ({perTxn.ai_cost_measurement_type} avg / txn)
                  </span>
                  <strong className="mono">${perTxn.ai_cost_usd} / txn</strong>
                </div>
                <div className="cost-bar-track">
                  <div
                    className="cost-bar-fill"
                    style={{
                      width: `${Math.min(100, (aiCostNum / autoTotalNum) * 100)}%`,
                      background: "var(--color-primary)",
                    }}
                  />
                </div>
              </div>

              <div className="cost-bar-row">
                <div className="row-between" style={{ fontSize: "0.84rem" }}>
                  <span>Cloud Infra + Odoo API (ESTIMATED / txn)</span>
                  <strong className="mono">${perTxn.infrastructure_cost_usd} / txn</strong>
                </div>
                <div className="cost-bar-track">
                  <div
                    className="cost-bar-fill"
                    style={{
                      width: `${Math.min(100, (infraCostNum / autoTotalNum) * 100)}%`,
                      background: "var(--color-info)",
                    }}
                  />
                </div>
              </div>

              <div className="cost-bar-row">
                <div className="row-between" style={{ fontSize: "0.84rem" }}>
                  <span>Manager HITL Review (ESTIMATED / txn)</span>
                  <strong className="mono">${perTxn.human_handling_cost_usd} / txn</strong>
                </div>
                <div className="cost-bar-track">
                  <div
                    className="cost-bar-fill"
                    style={{
                      width: `${Math.min(100, (humanCostNum / autoTotalNum) * 100)}%`,
                      background: "#d97706",
                    }}
                  />
                </div>
              </div>

              <div style={{ borderTop: "1px solid var(--color-border)", paddingTop: 12 }} className="stack-sm">
                <div className="cost-bar-row">
                  <div className="row-between" style={{ fontSize: "0.84rem" }}>
                    <strong>Total Automated Cost / Txn</strong>
                    <strong className="mono">
                      ${perTxn.total_automated_cost_usd} (₹{perTxn.total_automated_cost_inr})
                    </strong>
                  </div>
                  <div className="cost-bar-track">
                    <div
                      className="cost-bar-fill"
                      style={{
                        width: `${Math.min(100, (autoTotalNum / manualTotalNum) * 100)}%`,
                        background: "var(--color-success)",
                      }}
                    />
                  </div>
                </div>
                <div className="cost-bar-row">
                  <div className="row-between" style={{ fontSize: "0.84rem" }}>
                    <strong>Manual Paper Khaata + Reconciliation / Txn</strong>
                    <strong className="mono">
                      ${perTxn.manual_cost_per_txn_usd} (₹{perTxn.manual_cost_per_txn_inr})
                    </strong>
                  </div>
                  <div className="cost-bar-track">
                    <div className="cost-bar-fill" style={{ width: "100%", background: "#94a3b8" }} />
                  </div>
                </div>
              </div>
            </section>

            {/* Clear Data Source & Voice Session Quality Card */}
            <section className="card stack-sm">
              <div className="row-between">
                <h3 className="card-title">Voice Quality &amp; Measured vs. Assumed</h3>
                <StatusBadge value="MEASURED" />
              </div>

              {agentUsage && (
                <>
                  <div className="row-between" style={{ fontSize: "0.86rem" }}>
                    <span>Metered Audio (Committed Txns)</span>
                    <strong className="mono">
                      {agentUsage.total_audio_input_seconds}s in / {agentUsage.total_audio_output_seconds}s out
                    </strong>
                  </div>
                  <div className="row-between" style={{ fontSize: "0.86rem" }}>
                    <span>Metered Tokens (Committed Txns)</span>
                    <strong className="mono">
                      {agentUsage.total_tokens.toLocaleString("en-IN")} total ({agentUsage.total_input_tokens.toLocaleString("en-IN")} in /{" "}
                      {agentUsage.total_output_tokens.toLocaleString("en-IN")} out)
                    </strong>
                  </div>
                  <div className="row-between" style={{ fontSize: "0.86rem" }}>
                    <span>Barge-In Interruptions / Retries / Tool Calls</span>
                    <strong className="mono">
                      {agentUsage.total_barge_in_interruptions} / {agentUsage.total_retries} / {agentUsage.total_tool_calls}
                    </strong>
                  </div>
                </>
              )}

              <div className="alert alert-info" style={{ marginTop: 8 }}>
                <Info size={17} style={{ flexShrink: 0, marginTop: 2 }} />
                <div style={{ fontSize: "0.8rem" }}>
                  <strong>What is Real vs. Assumed:</strong>
                  <ul style={{ margin: "4px 0 0", paddingLeft: 16 }}>
                    <li>
                      <strong>MEASURED:</strong> Vertex AI tokens/audio, live Google Cloud Billing SKU rates, and BigQuery bytes billed.
                    </li>
                    <li>
                      <strong>ESTIMATED:</strong> Offline paper-khaata minutes ({perTxn.manual_processing_minutes} min), staff/manager wages, and ${economics.assumptions.monthly_fixed_operating_cost_usd}/mo fixed overhead (editable in Admin Console).
                    </li>
                  </ul>
                </div>
              </div>
            </section>
          </div>

          {/* Multi-Volume Scaling Table */}
          <section className="card">
            <div className="card-header">
              <div>
                <h3 className="card-title">Multi-Volume Monthly Operating Cost &amp; Net Benefit Projections</h3>
                <p className="card-subtitle">
                  Includes ${economics.assumptions.monthly_fixed_operating_cost_usd}/month fixed platform cost across{" "}
                  {economics.assumptions.working_days_per_month} working days/month
                </p>
              </div>
              <StatusBadge value="ESTIMATED" label="PROJECTED (ESTIMATED)" />
            </div>

            <div className="table-wrap">
              <table className="data-table">
                <thead>
                  <tr>
                    <th>Daily Txns</th>
                    <th>Monthly Txns</th>
                    <th>Monthly AI</th>
                    <th>Monthly Infra</th>
                    <th>Monthly HITL</th>
                    <th>Total Operating Cost</th>
                    <th>Manual Baseline</th>
                    <th>Monthly Net Benefit</th>
                    <th>ROI</th>
                  </tr>
                </thead>
                <tbody>
                  {economics.volume_projections.map((v) => (
                    <tr key={v.daily_transactions}>
                      <td style={{ fontWeight: 700 }}>{v.daily_transactions.toLocaleString("en-IN")}/day</td>
                      <td>{v.monthly_transactions.toLocaleString("en-IN")}</td>
                      <td className="mono">${v.monthly_ai_cost_usd}</td>
                      <td className="mono">${v.monthly_infra_cost_usd}</td>
                      <td className="mono">${v.monthly_human_hitl_cost_usd}</td>
                      <td className="mono">
                        <strong>${v.total_monthly_operating_cost_usd}</strong>
                        <div style={{ fontSize: "0.74rem", color: "var(--color-text-muted)" }}>
                          {formatINR(v.total_monthly_operating_cost_inr)}
                        </div>
                      </td>
                      <td className="mono">${v.monthly_manual_baseline_cost_usd}</td>
                      <td className="mono" style={{ color: "var(--color-success)", fontWeight: 800 }}>
                        ${v.monthly_net_benefit_usd}
                        <div style={{ fontSize: "0.74rem" }}>{formatINR(v.monthly_net_benefit_inr)}</div>
                      </td>
                      <td>
                        <StatusBadge value="COMPLETED" label={`${v.roi_pct}%`} />
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </section>

          {/* Per-Transaction Metered Cost Ledger */}
          <section className="card">
            <div className="card-header">
              <div>
                <h3 className="card-title">Per-Transaction Cost Ledger ({txns?.metered_count ?? 0} metered)</h3>
                <p className="card-subtitle">Real BigQuery cost rows joined with Firestore transactions</p>
              </div>
            </div>
            {!txns || txns.transactions.length === 0 ? (
              <EmptyState
                title="No transactions recorded yet"
                description="Commit a voice or draft transaction to observe live per-transaction metering rows from BigQuery."
              />
            ) : (
              <div className="table-wrap">
                <table className="data-table">
                  <thead>
                    <tr>
                      <th>Transaction</th>
                      <th>Retailer</th>
                      <th>Status</th>
                      <th>Measurement</th>
                      <th>Tokens</th>
                      <th>AI Cost</th>
                      <th>Infra + HITL</th>
                      <th>Total Cost</th>
                      <th>Net Savings</th>
                    </tr>
                  </thead>
                  <tbody>
                    {txns.transactions.slice(0, 20).map((row) => (
                      <tr key={row.transaction_id}>
                        <td className="mono">{row.transaction_id}</td>
                        <td>{row.retailer_id}</td>
                        <td>
                          <StatusBadge value={row.transaction_status} />
                        </td>
                        <td>
                          {row.measurement_type ? (
                            <StatusBadge value={row.measurement_type} />
                          ) : (
                            <span style={{ color: "var(--color-text-muted)" }}>Not metered</span>
                          )}
                        </td>
                        <td className="mono">
                          {row.metered ? (row.input_tokens || 0) + (row.output_tokens || 0) : "—"}
                        </td>
                        <td className="mono">{row.metered ? `$${row.measured_ai_cost_usd}` : "—"}</td>
                        <td className="mono">
                          {row.metered
                            ? `$${(Number(row.infrastructure_cost_usd || 0) + Number(row.human_handling_cost_usd || 0)).toFixed(6)}`
                            : "—"}
                        </td>
                        <td className="mono" style={{ fontWeight: 700 }}>
                          {row.metered ? `$${row.total_estimated_cost_usd}` : "—"}
                        </td>
                        <td className="mono" style={{ color: "var(--color-success)" }}>
                          {row.metered ? `$${row.net_savings_usd}` : "—"}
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
