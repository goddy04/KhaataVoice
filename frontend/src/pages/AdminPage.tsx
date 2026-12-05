import React, { useCallback, useEffect, useState } from "react";
import { Activity, DollarSign, PlusCircle, RefreshCw, Shield, Users } from "lucide-react";
import { api, ApiError, formatINR } from "../api/client";
import { ErrorBanner, LoadingState, SuccessBanner } from "../components/FeedbackStates";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import type {
  CostAssumptions,
  OdooSeedPolicySummary,
  PolicyRule,
  SystemStatusResponse,
  UserPublicProfile,
  UserRole,
} from "../types/api";

type AdminTab = "users" | "policies" | "assumptions" | "health";

export const AdminPage: React.FC = () => {
  const { hasPermission } = useAuth();
  const isAdmin = hasPermission("admin:users:manage") || hasPermission("admin:policies:manage");

  const [tab, setTab] = useState<AdminTab>("users");
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);
  const [successMsg, setSuccessMsg] = useState<string | null>(null);

  // Data
  const [users, setUsers] = useState<UserPublicProfile[]>([]);
  const [policies, setPolicies] = useState<PolicyRule[]>([]);
  const [odooSeedPolicies, setOdooSeedPolicies] = useState<OdooSeedPolicySummary[]>([]);
  const [assumptions, setAssumptions] = useState<CostAssumptions | null>(null);
  const [health, setHealth] = useState<SystemStatusResponse | null>(null);

  // Create User form
  const [newUserName, setNewUserName] = useState("");
  const [newUserEmail, setNewUserEmail] = useState("");
  const [newUserPassword, setNewUserPassword] = useState("");
  const [newUserRole, setNewUserRole] = useState<UserRole>("FIELD_REPRESENTATIVE");
  const [newUserRetailers, setNewUserRetailers] = useState("KV-RET-001,KV-RET-003");

  // Edit User Retailer Assignment inline
  const [editingUserId, setEditingUserId] = useState<string | null>(null);
  const [editRetailersText, setEditRetailersText] = useState("");

  // Create Policy form
  const [newPolicyName, setNewPolicyName] = useState("");
  const [newPolicyType, setNewPolicyType] = useState<PolicyRule["policy_type"]>("RETURN_CAP");
  const [newPolicyScope, setNewPolicyScope] = useState("ALL");
  const [newPolicyLimit, setNewPolicyLimit] = useState("2000.00");
  const [newPolicyReq, setNewPolicyReq] = useState<PolicyRule["approval_requirement"]>("MANAGER_APPROVAL");

  const loadAll = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const [uRes, pRes, cRes, hRes] = await Promise.all([
        api.admin.listUsers(),
        api.admin.listPolicies(),
        api.admin.getCostAssumptions(),
        api.admin.health(),
      ]);
      setUsers(uRes.users);
      setPolicies(pRes.policies);
      setOdooSeedPolicies(pRes.odoo_seed_policies);
      setAssumptions(cRes);
      setHealth(hRes);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to load admin console.");
    } finally {
      setLoading(false);
    }
  }, []);

  useEffect(() => {
    if (isAdmin) loadAll();
  }, [isAdmin, loadAll]);

  if (!isAdmin) {
    return (
      <div className="card">
        <ErrorBanner message="Administrator permissions (DISTRIBUTOR_ADMIN) are required to access this page." />
      </div>
    );
  }

  const handleCreateUser = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    try {
      const assigned = newUserRetailers
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const created = await api.admin.createUser({
        name: newUserName.trim(),
        email: newUserEmail.trim(),
        password: newUserPassword,
        role: newUserRole,
        assigned_retailer_ids: assigned,
      });
      setUsers((prev) => [created, ...prev]);
      setNewUserName("");
      setNewUserEmail("");
      setNewUserPassword("");
      setSuccessMsg(`Created user ${created.email} (${created.role}).`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create user.");
    }
  };

  const handleSaveUserRetailers = async (userId: string) => {
    setError(null);
    setSuccessMsg(null);
    try {
      const list = editRetailersText
        .split(",")
        .map((s) => s.trim())
        .filter(Boolean);
      const updated = await api.admin.updateUser(userId, { assigned_retailer_ids: list });
      setUsers((prev) => prev.map((u) => (u.id === userId ? updated : u)));
      setEditingUserId(null);
      setSuccessMsg(`Updated assigned retailers for ${updated.email}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update user.");
    }
  };

  const handleCreatePolicy = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    setSuccessMsg(null);
    try {
      const saved = await api.admin.createPolicy({
        policy_name: newPolicyName.trim(),
        policy_type: newPolicyType,
        retailer_scope: newPolicyScope.trim() || "ALL",
        configured_limit: Number(newPolicyLimit || 0).toFixed(2),
        approval_requirement: newPolicyReq,
        active_status: true,
      });
      setPolicies((prev) => [saved, ...prev]);
      setNewPolicyName("");
      setSuccessMsg(`Created dynamic policy "${saved.policy_name}" (active immediately).`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to create policy rule.");
    }
  };

  const handleTogglePolicy = async (rule: PolicyRule) => {
    setError(null);
    setSuccessMsg(null);
    try {
      const updated = await api.admin.updatePolicy(rule.id, { active_status: !rule.active_status });
      setPolicies((prev) => prev.map((p) => (p.id === rule.id ? updated : p)));
      setSuccessMsg(`Policy "${updated.policy_name}" is now ${updated.active_status ? "ACTIVE" : "INACTIVE"}.`);
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to toggle policy.");
    }
  };

  const handleSaveAssumptions = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!assumptions) return;
    setError(null);
    setSuccessMsg(null);
    try {
      const saved = await api.admin.updateCostAssumptions({
        ai_text_input_rate_per_1m_usd: assumptions.ai_text_input_rate_per_1m_usd,
        ai_audio_input_rate_per_1m_usd: assumptions.ai_audio_input_rate_per_1m_usd,
        ai_text_output_rate_per_1m_usd: assumptions.ai_text_output_rate_per_1m_usd,
        ai_audio_output_rate_per_1m_usd: assumptions.ai_audio_output_rate_per_1m_usd,
        ai_audio_tokens_per_second: assumptions.ai_audio_tokens_per_second,
        cloud_run_cost_per_txn_usd: assumptions.cloud_run_cost_per_txn_usd,
        firestore_ops_cost_per_txn_usd: assumptions.firestore_ops_cost_per_txn_usd,
        bigquery_ops_cost_per_txn_usd: assumptions.bigquery_ops_cost_per_txn_usd,
        erp_api_overhead_per_txn_usd: assumptions.erp_api_overhead_per_txn_usd,
        manager_hourly_wage_usd: assumptions.manager_hourly_wage_usd,
        hitl_review_minutes_per_exception: assumptions.hitl_review_minutes_per_exception,
        manual_processing_minutes_per_txn: assumptions.manual_processing_minutes_per_txn,
        automated_processing_minutes_per_txn: assumptions.automated_processing_minutes_per_txn,
        manual_staff_hourly_wage_usd: assumptions.manual_staff_hourly_wage_usd,
        monthly_fixed_operating_cost_usd: assumptions.monthly_fixed_operating_cost_usd,
        working_days_per_month: assumptions.working_days_per_month,
        usd_to_inr_rate: assumptions.usd_to_inr_rate,
      });
      setAssumptions(saved);
      setSuccessMsg("Cost assumptions saved to Cloud Firestore and recorded in BigQuery audit log.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to update cost assumptions.");
    }
  };

  const handleResetAssumptions = async () => {
    setError(null);
    setSuccessMsg(null);
    try {
      const defaults = await api.admin.resetCostAssumptions();
      setAssumptions(defaults);
      setSuccessMsg("Reset cost assumptions to published Vertex AI Gemini 2.5 Flash Live & baseline defaults.");
    } catch (err) {
      setError(err instanceof ApiError ? err.message : "Failed to reset cost assumptions.");
    }
  };

  return (
    <div className="stack-md">
      <div className="page-header">
        <div>
          <h2 className="page-title">Distributor Administrator Console</h2>
          <p className="page-description">
            Manage users, retailer beat assignments, dynamic policies, cost assumptions, and live GCP/Odoo health
          </p>
        </div>
        <button type="button" className="btn btn-secondary" onClick={loadAll} disabled={loading}>
          <RefreshCw size={15} />
          Refresh
        </button>
      </div>

      <div className="tab-bar" role="tablist">
        <button
          type="button"
          role="tab"
          aria-selected={tab === "users"}
          className={`tab-btn ${tab === "users" ? "active" : ""}`}
          onClick={() => setTab("users")}
        >
          <Users size={16} />
          Users &amp; Roles ({users.length})
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "policies"}
          className={`tab-btn ${tab === "policies" ? "active" : ""}`}
          onClick={() => setTab("policies")}
        >
          <Shield size={16} />
          Policies ({policies.length} + {odooSeedPolicies.length} Odoo)
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "assumptions"}
          className={`tab-btn ${tab === "assumptions" ? "active" : ""}`}
          onClick={() => setTab("assumptions")}
        >
          <DollarSign size={16} />
          Cost Assumptions
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "health"}
          className={`tab-btn ${tab === "health" ? "active" : ""}`}
          onClick={() => setTab("health")}
        >
          <Activity size={16} />
          Integration Health
        </button>
      </div>

      {error && <ErrorBanner message={error} onRetry={loadAll} />}
      {successMsg && <SuccessBanner message={successMsg} />}

      {loading ? (
        <LoadingState message="Loading administrator configuration..." />
      ) : (
        <>
          {/* TAB 1: USERS */}
          {tab === "users" && (
            <div className="stack-md">
              <form onSubmit={handleCreateUser} className="card form-stack">
                <h3 className="card-title">Create New User</h3>
                <div className="form-row">
                  <div className="form-field">
                    <label htmlFor="admin-user-name" className="form-label">Full Name</label>
                    <input
                      id="admin-user-name"
                      className="form-input"
                      value={newUserName}
                      onChange={(e) => setNewUserName(e.target.value)}
                      required
                    />
                  </div>
                  <div className="form-field">
                    <label htmlFor="admin-user-email" className="form-label">Email</label>
                    <input
                      id="admin-user-email"
                      type="email"
                      className="form-input"
                      value={newUserEmail}
                      onChange={(e) => setNewUserEmail(e.target.value)}
                      required
                    />
                  </div>
                </div>
                <div className="form-row">
                  <div className="form-field">
                    <label htmlFor="admin-user-pass" className="form-label">Temporary Password (min 6 chars)</label>
                    <input
                      id="admin-user-pass"
                      type="password"
                      className="form-input"
                      value={newUserPassword}
                      onChange={(e) => setNewUserPassword(e.target.value)}
                      required
                    />
                  </div>
                  <div className="form-field">
                    <label htmlFor="admin-user-role" className="form-label">Role</label>
                    <select
                      id="admin-user-role"
                      className="form-select"
                      value={newUserRole}
                      onChange={(e) => setNewUserRole(e.target.value as UserRole)}
                    >
                      <option value="FIELD_REPRESENTATIVE">FIELD_REPRESENTATIVE</option>
                      <option value="DELIVERY_REPRESENTATIVE">DELIVERY_REPRESENTATIVE</option>
                      <option value="SALES_MANAGER">SALES_MANAGER</option>
                      <option value="DISTRIBUTOR_ADMIN">DISTRIBUTOR_ADMIN</option>
                      <option value="AUDITOR">AUDITOR</option>
                    </select>
                  </div>
                </div>
                <div className="form-field">
                  <label htmlFor="admin-user-retailers" className="form-label">
                    Assigned Retailer Codes (comma-separated for reps)
                  </label>
                  <input
                    id="admin-user-retailers"
                    className="form-input"
                    value={newUserRetailers}
                    onChange={(e) => setNewUserRetailers(e.target.value)}
                  />
                </div>
                <div>
                  <button type="submit" className="btn btn-primary btn-sm">
                    <PlusCircle size={15} />
                    Create User
                  </button>
                </div>
              </form>

              <section className="card">
                <h3 className="card-title" style={{ marginBottom: 12 }}>Distributor Users</h3>
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Name / Email</th>
                        <th>Role</th>
                        <th>Status</th>
                        <th>Assigned Retailers</th>
                        <th>Action</th>
                      </tr>
                    </thead>
                    <tbody>
                      {users.map((u) => (
                        <tr key={u.id}>
                          <td>
                            <strong>{u.name}</strong>
                            <div style={{ fontSize: "0.8rem", color: "var(--color-text-muted)" }}>{u.email}</div>
                          </td>
                          <td>
                            <StatusBadge value={u.role} variant="info" />
                          </td>
                          <td>
                            <StatusBadge value={u.status} />
                          </td>
                          <td className="mono">
                            {editingUserId === u.id ? (
                              <input
                                aria-label="Edit assigned retailer codes"
                                className="form-input"
                                value={editRetailersText}
                                onChange={(e) => setEditRetailersText(e.target.value)}
                              />
                            ) : u.assigned_retailer_ids.length > 0 ? (
                              u.assigned_retailer_ids.join(", ")
                            ) : (
                              "Distributor-wide / None"
                            )}
                          </td>
                          <td>
                            {editingUserId === u.id ? (
                              <div className="row-gap">
                                <button
                                  type="button"
                                  className="btn btn-primary btn-sm"
                                  onClick={() => handleSaveUserRetailers(u.id)}
                                >
                                  Save
                                </button>
                                <button
                                  type="button"
                                  className="btn btn-secondary btn-sm"
                                  onClick={() => setEditingUserId(null)}
                                >
                                  Cancel
                                </button>
                              </div>
                            ) : (
                              <button
                                type="button"
                                className="btn btn-secondary btn-sm"
                                onClick={() => {
                                  setEditingUserId(u.id);
                                  setEditRetailersText(u.assigned_retailer_ids.join(", "));
                                }}
                              >
                                Edit Retailers
                              </button>
                            )}
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>
          )}

          {/* TAB 2: POLICIES */}
          {tab === "policies" && (
            <div className="stack-md">
              <form onSubmit={handleCreatePolicy} className="card form-stack">
                <h3 className="card-title">Create Dynamic Policy Rule</h3>
                <div className="form-row">
                  <div className="form-field">
                    <label htmlFor="pol-name" className="form-label">Policy Name</label>
                    <input
                      id="pol-name"
                      className="form-input"
                      placeholder="e.g. Damaged Goods Return Cap"
                      value={newPolicyName}
                      onChange={(e) => setNewPolicyName(e.target.value)}
                      required
                    />
                  </div>
                  <div className="form-field">
                    <label htmlFor="pol-type" className="form-label">Policy Type</label>
                    <select
                      id="pol-type"
                      className="form-select"
                      value={newPolicyType}
                      onChange={(e) => setNewPolicyType(e.target.value as PolicyRule["policy_type"])}
                    >
                      <option value="RETURN_CAP">RETURN_CAP</option>
                      <option value="APPROVAL_THRESHOLD">APPROVAL_THRESHOLD</option>
                      <option value="CREDIT_LIMIT">CREDIT_LIMIT</option>
                      <option value="TRANSACTION_TYPE_RESTRICTION">TRANSACTION_TYPE_RESTRICTION</option>
                      <option value="RETAILER_STATUS">RETAILER_STATUS</option>
                    </select>
                  </div>
                </div>
                <div className="form-row">
                  <div className="form-field">
                    <label htmlFor="pol-limit" className="form-label">Configured Limit (INR)</label>
                    <input
                      id="pol-limit"
                      type="number"
                      min="0"
                      step="0.01"
                      className="form-input"
                      value={newPolicyLimit}
                      onChange={(e) => setNewPolicyLimit(e.target.value)}
                      required
                    />
                  </div>
                  <div className="form-field">
                    <label htmlFor="pol-req" className="form-label">Enforcement Action</label>
                    <select
                      id="pol-req"
                      className="form-select"
                      value={newPolicyReq}
                      onChange={(e) => setNewPolicyReq(e.target.value as PolicyRule["approval_requirement"])}
                    >
                      <option value="MANAGER_APPROVAL">MANAGER_APPROVAL (HITL)</option>
                      <option value="BLOCK">BLOCK (Hard Reject)</option>
                      <option value="NONE">NONE (Advisory)</option>
                    </select>
                  </div>
                </div>
                <div className="form-field">
                  <label htmlFor="pol-scope" className="form-label">Retailer Scope (`ALL` or code like `KV-RET-001`)</label>
                  <input
                    id="pol-scope"
                    className="form-input"
                    value={newPolicyScope}
                    onChange={(e) => setNewPolicyScope(e.target.value)}
                  />
                </div>
                <div>
                  <button type="submit" className="btn btn-primary btn-sm">
                    <PlusCircle size={15} />
                    Create Policy Rule
                  </button>
                </div>
              </form>

              <section className="card">
                <h3 className="card-title" style={{ marginBottom: 12 }}>Configurable Firestore Policy Rules</h3>
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Policy</th>
                        <th>Type</th>
                        <th>Scope</th>
                        <th>Limit</th>
                        <th>Requirement</th>
                        <th>Status</th>
                        <th>Toggle</th>
                      </tr>
                    </thead>
                    <tbody>
                      {policies.map((p) => (
                        <tr key={p.id}>
                          <td>
                            <strong>{p.policy_name}</strong>
                            <div className="mono" style={{ color: "var(--color-text-muted)" }}>{p.id}</div>
                          </td>
                          <td>{p.policy_type}</td>
                          <td className="mono">{p.retailer_scope}</td>
                          <td style={{ fontWeight: 700 }}>{formatINR(p.configured_limit)}</td>
                          <td>
                            <StatusBadge value={p.approval_requirement === "BLOCK" ? "BLOCKED" : "AWAITING_MANAGER_APPROVAL"} label={p.approval_requirement} />
                          </td>
                          <td>
                            <StatusBadge value={p.active_status ? "ACTIVE" : "INACTIVE"} />
                          </td>
                          <td>
                            <button
                              type="button"
                              className="btn btn-secondary btn-sm"
                              onClick={() => handleTogglePolicy(p)}
                            >
                              {p.active_status ? "Disable" : "Enable"}
                            </button>
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>

              <section className="card">
                <h3 className="card-title" style={{ marginBottom: 12 }}>Live Odoo Seed Credit Policies</h3>
                <div className="table-wrap">
                  <table className="data-table">
                    <thead>
                      <tr>
                        <th>Retailer</th>
                        <th>Credit Limit</th>
                        <th>Outstanding Balance</th>
                        <th>Account Status</th>
                        <th>Source</th>
                      </tr>
                    </thead>
                    <tbody>
                      {odooSeedPolicies.map((s) => (
                        <tr key={s.retailer_id}>
                          <td>
                            <strong>{s.retailer_name}</strong> <span className="mono">({s.retailer_id})</span>
                          </td>
                          <td>{formatINR(s.credit_limit)}</td>
                          <td>{formatINR(s.outstanding_balance)}</td>
                          <td>
                            <StatusBadge value={s.account_status} />
                          </td>
                          <td>
                            <StatusBadge value="LIVE_ODOO_ERP" label={s.source} />
                          </td>
                        </tr>
                      ))}
                    </tbody>
                  </table>
                </div>
              </section>
            </div>
          )}

          {/* TAB 3: COST ASSUMPTIONS */}
          {tab === "assumptions" && assumptions && (
            <form onSubmit={handleSaveAssumptions} className="card form-stack">
              <div className="row-between">
                <div>
                  <h3 className="card-title">Unit Economics Pricing &amp; Baseline Assumptions</h3>
                  <p className="card-subtitle">
                    Stored per distributor in Firestore. Immediately updates Vertex AI costing, savings &amp; ROI projections.
                  </p>
                </div>
                <button type="button" className="btn btn-secondary btn-sm" onClick={handleResetAssumptions}>
                  Reset to Published Defaults
                </button>
              </div>

              <strong style={{ fontSize: "0.86rem", color: "var(--color-primary)" }}>
                Vertex AI Gemini 2.5 Flash Live Rates (USD / 1M Tokens)
              </strong>
              <div className="form-row">
                <div className="form-field">
                  <label htmlFor="ca-ai-text-in" className="form-label">Text Input Rate ($ / 1M tokens)</label>
                  <input
                    id="ca-ai-text-in"
                    type="number"
                    step="0.01"
                    className="form-input"
                    value={assumptions.ai_text_input_rate_per_1m_usd}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, ai_text_input_rate_per_1m_usd: e.target.value })
                    }
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="ca-ai-aud-in" className="form-label">Audio Input Rate ($ / 1M tokens)</label>
                  <input
                    id="ca-ai-aud-in"
                    type="number"
                    step="0.01"
                    className="form-input"
                    value={assumptions.ai_audio_input_rate_per_1m_usd}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, ai_audio_input_rate_per_1m_usd: e.target.value })
                    }
                  />
                </div>
              </div>
              <div className="form-row">
                <div className="form-field">
                  <label htmlFor="ca-ai-text-out" className="form-label">Text Output Rate ($ / 1M tokens)</label>
                  <input
                    id="ca-ai-text-out"
                    type="number"
                    step="0.01"
                    className="form-input"
                    value={assumptions.ai_text_output_rate_per_1m_usd}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, ai_text_output_rate_per_1m_usd: e.target.value })
                    }
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="ca-ai-aud-out" className="form-label">Audio Output Rate ($ / 1M tokens)</label>
                  <input
                    id="ca-ai-aud-out"
                    type="number"
                    step="0.01"
                    className="form-input"
                    value={assumptions.ai_audio_output_rate_per_1m_usd}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, ai_audio_output_rate_per_1m_usd: e.target.value })
                    }
                  />
                </div>
              </div>

              <strong style={{ fontSize: "0.86rem", color: "var(--color-primary)", marginTop: 6 }}>
                Estimated Cloud &amp; ERP Infrastructure Costs (USD / Transaction)
              </strong>
              <div className="form-row">
                <div className="form-field">
                  <label htmlFor="ca-cloudrun" className="form-label">Cloud Run Compute ($ / txn)</label>
                  <input
                    id="ca-cloudrun"
                    type="number"
                    step="0.00001"
                    className="form-input"
                    value={assumptions.cloud_run_cost_per_txn_usd}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, cloud_run_cost_per_txn_usd: e.target.value })
                    }
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="ca-firestore" className="form-label">Firestore Operations ($ / txn)</label>
                  <input
                    id="ca-firestore"
                    type="number"
                    step="0.00001"
                    className="form-input"
                    value={assumptions.firestore_ops_cost_per_txn_usd}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, firestore_ops_cost_per_txn_usd: e.target.value })
                    }
                  />
                </div>
              </div>
              <div className="form-row">
                <div className="form-field">
                  <label htmlFor="ca-bq" className="form-label">BigQuery Operations ($ / txn)</label>
                  <input
                    id="ca-bq"
                    type="number"
                    step="0.00001"
                    className="form-input"
                    value={assumptions.bigquery_ops_cost_per_txn_usd}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, bigquery_ops_cost_per_txn_usd: e.target.value })
                    }
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="ca-erp" className="form-label">Odoo ERP API Overhead ($ / txn)</label>
                  <input
                    id="ca-erp"
                    type="number"
                    step="0.00001"
                    className="form-input"
                    value={assumptions.erp_api_overhead_per_txn_usd}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, erp_api_overhead_per_txn_usd: e.target.value })
                    }
                  />
                </div>
              </div>

              <strong style={{ fontSize: "0.86rem", color: "var(--color-primary)", marginTop: 6 }}>
                Manual Baseline, HITL Review &amp; Fixed Monthly Overhead
              </strong>
              <div className="form-row">
                <div className="form-field">
                  <label htmlFor="ca-manual-min" className="form-label">Manual Processing Time (minutes/txn)</label>
                  <input
                    id="ca-manual-min"
                    type="number"
                    step="0.05"
                    className="form-input"
                    value={assumptions.manual_processing_minutes_per_txn}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, manual_processing_minutes_per_txn: e.target.value })
                    }
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="ca-manual-wage" className="form-label">Manual Staff Hourly Wage (USD)</label>
                  <input
                    id="ca-manual-wage"
                    type="number"
                    step="0.10"
                    className="form-input"
                    value={assumptions.manual_staff_hourly_wage_usd}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, manual_staff_hourly_wage_usd: e.target.value })
                    }
                  />
                </div>
              </div>
              <div className="form-row">
                <div className="form-field">
                  <label htmlFor="ca-mgr-wage" className="form-label">Manager Hourly Wage (USD)</label>
                  <input
                    id="ca-mgr-wage"
                    type="number"
                    step="0.10"
                    className="form-input"
                    value={assumptions.manager_hourly_wage_usd}
                    onChange={(e) => setAssumptions({ ...assumptions, manager_hourly_wage_usd: e.target.value })}
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="ca-hitl-min" className="form-label">HITL Review Time (minutes/exception)</label>
                  <input
                    id="ca-hitl-min"
                    type="number"
                    step="0.10"
                    className="form-input"
                    value={assumptions.hitl_review_minutes_per_exception}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, hitl_review_minutes_per_exception: e.target.value })
                    }
                  />
                </div>
              </div>
              <div className="form-row">
                <div className="form-field">
                  <label htmlFor="ca-fixed" className="form-label">Monthly Fixed Operating Cost (USD)</label>
                  <input
                    id="ca-fixed"
                    type="number"
                    step="1"
                    className="form-input"
                    value={assumptions.monthly_fixed_operating_cost_usd}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, monthly_fixed_operating_cost_usd: e.target.value })
                    }
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="ca-days" className="form-label">Working Days / Month</label>
                  <input
                    id="ca-days"
                    type="number"
                    min="1"
                    max="31"
                    className="form-input"
                    value={assumptions.working_days_per_month}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, working_days_per_month: Number(e.target.value) || 26 })
                    }
                  />
                </div>
              </div>
              <div className="form-row">
                <div className="form-field">
                  <label htmlFor="ca-fx" className="form-label">USD → INR Display Rate</label>
                  <input
                    id="ca-fx"
                    type="number"
                    step="0.10"
                    className="form-input"
                    value={assumptions.usd_to_inr_rate}
                    onChange={(e) => setAssumptions({ ...assumptions, usd_to_inr_rate: e.target.value })}
                  />
                </div>
                <div className="form-field">
                  <label htmlFor="ca-tps" className="form-label">Audio Tokens / Second (Vertex AI)</label>
                  <input
                    id="ca-tps"
                    type="number"
                    min="1"
                    max="200"
                    className="form-input"
                    value={assumptions.ai_audio_tokens_per_second}
                    onChange={(e) =>
                      setAssumptions({ ...assumptions, ai_audio_tokens_per_second: Number(e.target.value) || 25 })
                    }
                  />
                </div>
              </div>
              <div>
                <button type="submit" className="btn btn-primary">
                  Save Cost Assumptions
                </button>
              </div>
            </form>
          )}

          {/* TAB 4: INTEGRATION HEALTH */}
          {tab === "health" && health && (
            <div className="grid-2">
              <section className="card stack-sm">
                <h3 className="card-title">Cloud Persistence &amp; Analytics</h3>
                <div className="row-between">
                  <span>Persistence Mode</span>
                  <StatusBadge value={health.persistence.persistence_mode} />
                </div>
                <div className="row-between">
                  <span>Operational DB ({health.persistence.operational.engine})</span>
                  <StatusBadge value={health.persistence.operational.status === "healthy" ? "ACTIVE" : "FAILED"} label={health.persistence.operational.status} />
                </div>
                <div className="row-between">
                  <span>Analytics ({health.persistence.analytics.engine})</span>
                  <StatusBadge value={health.persistence.analytics.status === "healthy" ? "ACTIVE" : "FAILED"} label={health.persistence.analytics.status} />
                </div>
              </section>
              <section className="card stack-sm">
                <h3 className="card-title">Live Odoo ERP &amp; Vertex AI</h3>
                <div className="row-between">
                  <span>ERP Mode</span>
                  <StatusBadge value={health.erp.integration_mode} />
                </div>
                <div className="row-between">
                  <span>ERP Status ({health.erp.database || "ERP"})</span>
                  <StatusBadge value={health.erp.status === "healthy" ? "ACTIVE" : "FAILED"} label={health.erp.status} />
                </div>
                <div className="row-between">
                  <span>Vertex AI Live Model</span>
                  <span className="mono">{health.config.gemini_live_model || "—"}</span>
                </div>
              </section>
            </div>
          )}
        </>
      )}
    </div>
  );
};
