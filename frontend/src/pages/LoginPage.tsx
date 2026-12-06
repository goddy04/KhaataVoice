import React, { useEffect, useMemo, useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { ArrowRight, Lock, Mail, Mic, Shield, UserCheck, Users } from "lucide-react";
import { api, ApiError } from "../api/client";
import { EmptyState, ErrorBanner, LoadingState } from "../components/FeedbackStates";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";
import type { UserPublicProfile, UserRole } from "../types/api";

interface RoleSectionConfig {
  role: UserRole;
  title: string;
  alwaysShow: boolean;
  description: string;
}

const ROLE_SECTIONS: RoleSectionConfig[] = [
  {
    role: "FIELD_REPRESENTATIVE",
    title: "Field Representatives",
    alwaysShow: true,
    description: "Voice & UI collections, returns, confirmation, and Odoo commits for assigned retailers.",
  },
  {
    role: "DELIVERY_REPRESENTATIVE",
    title: "Delivery Representatives",
    alwaysShow: false,
    description: "Route delivery collections and policy-checked ERP settlements.",
  },
  {
    role: "SALES_MANAGER",
    title: "Managers",
    alwaysShow: true,
    description: "HITL exception review, live Odoo credit context inspection, and approval decisions.",
  },
  {
    role: "DISTRIBUTOR_ADMIN",
    title: "Admins",
    alwaysShow: true,
    description: "Distributor policies, user administration, system health, and unit economics.",
  },
  {
    role: "AUDITOR",
    title: "Auditors",
    alwaysShow: false,
    description: "Read-only SHA-256 BigQuery audit trail inspection and compliance verification.",
  },
];

export const LoginPage: React.FC = () => {
  const { user, systemStatus, login, quickLogin } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from || "/dashboard";

  const [useQuickLogin, setUseQuickLogin] = useState(true);
  const [users, setUsers] = useState<UserPublicProfile[]>([]);
  const [quickLoginEnabled, setQuickLoginEnabled] = useState(true);
  const [loadingUsers, setLoadingUsers] = useState(true);
  const [signingInUserId, setSigningInUserId] = useState<string | null>(null);

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let active = true;
    setLoadingUsers(true);
    api.auth
      .quickLoginUsers()
      .then((res) => {
        if (!active) return;
        setQuickLoginEnabled(res.enabled);
        setUsers(res.users);
        if (!res.enabled) {
          setUseQuickLogin(false);
        }
      })
      .catch((err) => {
        if (!active) return;
        setError(err instanceof ApiError ? err.message : "Failed to load user directory.");
      })
      .finally(() => {
        if (active) setLoadingUsers(false);
      });
    return () => {
      active = false;
    };
  }, []);

  const groupedSections = useMemo(() => {
    return ROLE_SECTIONS.map((section) => ({
      ...section,
      members: users.filter((u) => u.role === section.role),
    })).filter((section) => section.alwaysShow || section.members.length > 0);
  }, [users]);

  if (user) {
    return <Navigate to={from} replace />;
  }

  const handleSelectUser = async (selected: UserPublicProfile) => {
    setError(null);
    setSigningInUserId(selected.id);
    try {
      await quickLogin(selected.id);
      navigate(from, { replace: true });
    } catch (err) {
      if (err instanceof ApiError) {
        setError(err.message);
      } else {
        setError("Quick sign-in failed. Please try another user account.");
      }
    } finally {
      setSigningInUserId(null);
    }
  };

  const handleCredentialSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setError(null);
    if (!email.trim() || !password) {
      setError("Please enter both your email address and password.");
      return;
    }
    setSubmitting(true);
    try {
      await login(email.trim(), password);
      navigate(from, { replace: true });
    } catch (err) {
      if (err instanceof ApiError) {
        if (err.status === 429) {
          setError("Too many login attempts. Please wait a minute before trying again.");
        } else {
          setError(err.message);
        }
      } else {
        setError("Authentication failed. Please check your credentials and try again.");
      }
    } finally {
      setSubmitting(false);
    }
  };

  const persistenceMode = systemStatus?.persistence?.persistence_mode;
  const erpMode = systemStatus?.erp?.integration_mode;

  const renderSectionIcon = (role: UserRole) => {
    if (role === "SALES_MANAGER") return <UserCheck size={16} />;
    if (role === "DISTRIBUTOR_ADMIN" || role === "AUDITOR") return <Shield size={16} />;
    return <Users size={16} />;
  };

  return (
    <div className="login-shell">
      <div className="login-card">
        <div className="row-between" style={{ marginBottom: 16 }}>
          <div className="row-gap">
            <div className="sidebar-logo" style={{ width: 42, height: 42 }}>
              <Mic size={22} />
            </div>
            <div>
              <h1 style={{ margin: 0, fontSize: "1.35rem", fontWeight: 800 }}>KhaataVoice</h1>
              <div style={{ fontSize: "0.84rem", color: "var(--color-text-secondary)" }}>
                FMCG Field Distribution Voice &amp; ERP Platform
              </div>
            </div>
          </div>

          {(persistenceMode || erpMode) && (
            <div className="row-gap">
              {persistenceMode && <StatusBadge value={persistenceMode} label={`DB: ${persistenceMode}`} />}
              {erpMode && <StatusBadge value={erpMode} label={`ERP: ${erpMode}`} />}
            </div>
          )}
        </div>

        {/* Quick Login Toggle */}
        <div
          className="row-between"
          style={{
            padding: "10px 14px",
            borderRadius: "var(--radius-md)",
            background: "var(--color-surface-subtle)",
            border: "1px solid var(--color-border)",
            marginBottom: 18,
          }}
        >
          <div>
            <div style={{ fontWeight: 700, fontSize: "0.9rem" }}>Quick Login</div>
            <div style={{ fontSize: "0.78rem", color: "var(--color-text-muted)" }}>
              {!quickLoginEnabled
                ? "Quick login is disabled by server configuration (JURY_QUICK_LOGIN_ENABLED=false)."
                : useQuickLogin
                  ? "Jury demo mode enabled"
                  : "Standard mode"}
            </div>
          </div>
          <label
            className="row-gap"
            style={{
              cursor: quickLoginEnabled ? "pointer" : "not-allowed",
              fontSize: "0.84rem",
              fontWeight: 600,
              gap: 8,
            }}
          >
            <input
              type="checkbox"
              role="switch"
              aria-label="Quick Login"
              checked={useQuickLogin}
              disabled={!quickLoginEnabled}
              onChange={(e) => {
                setUseQuickLogin(e.target.checked);
                setError(null);
              }}
              style={{ width: 17, height: 17, accentColor: "var(--color-primary)" }}
            />
            <span>{useQuickLogin ? "On" : "Off"}</span>
          </label>
        </div>

        {error && (
          <div style={{ marginBottom: 16 }}>
            <ErrorBanner message={error} />
          </div>
        )}

        {useQuickLogin ? (
          loadingUsers ? (
            <LoadingState message="Loading available role accounts..." />
          ) : users.length === 0 ? (
            <EmptyState
              title="No active user accounts found"
              description="Seed active users in the database (e.g. using bootstrap_user.py) or toggle Quick Login off to sign in manually."
            />
          ) : (
            <div className="stack-md">
              {groupedSections.map((section) => (
                <section key={section.role} className="stack-sm">
                  <div className="row-between">
                    <div className="row-gap" style={{ fontWeight: 700, fontSize: "0.95rem" }}>
                      {renderSectionIcon(section.role)}
                      <span>{section.title}</span>
                    </div>
                    <span style={{ fontSize: "0.78rem", color: "var(--color-text-muted)" }}>
                      {section.members.length} account{section.members.length === 1 ? "" : "s"}
                    </span>
                  </div>
                  <div style={{ fontSize: "0.79rem", color: "var(--color-text-muted)", marginTop: -4 }}>
                    {section.description}
                  </div>

                  {section.members.length === 0 ? (
                    <div
                      style={{
                        padding: "10px 12px",
                        borderRadius: "var(--radius-md)",
                        border: "1px dashed var(--color-border)",
                        fontSize: "0.82rem",
                        color: "var(--color-text-muted)",
                      }}
                    >
                      No active accounts in this role.
                    </div>
                  ) : (
                    <div className="jury-user-grid">
                      {section.members.map((member) => {
                        const isSigningIn = signingInUserId === member.id;
                        return (
                          <button
                            key={member.id}
                            type="button"
                            className="jury-user-card"
                            onClick={() => handleSelectUser(member)}
                            disabled={signingInUserId !== null}
                          >
                            <div className="row-between" style={{ width: "100%" }}>
                              <strong style={{ fontSize: "0.95rem" }}>{member.name}</strong>
                              <StatusBadge value={member.role} />
                            </div>
                            <div style={{ fontSize: "0.8rem", color: "var(--color-text-secondary)" }}>
                              {member.email}
                            </div>
                            <div className="row-between" style={{ width: "100%", marginTop: 4 }}>
                              <span style={{ fontSize: "0.75rem", color: "var(--color-text-muted)" }}>
                                Dist: <span className="mono">{member.assigned_distributor}</span>
                                {member.assigned_retailer_ids.length > 0 && (
                                  <> · {member.assigned_retailer_ids.length} retailer(s)</>
                                )}
                              </span>
                              <span
                                className="row-gap"
                                style={{
                                  gap: 4,
                                  fontSize: "0.8rem",
                                  fontWeight: 700,
                                  color: "var(--color-primary)",
                                }}
                              >
                                {isSigningIn ? "Signing in..." : "Login"}
                                <ArrowRight size={14} />
                              </span>
                            </div>
                          </button>
                        );
                      })}
                    </div>
                  )}
                </section>
              ))}
            </div>
          )
        ) : (
          <form onSubmit={handleCredentialSubmit} className="form-stack" noValidate>
            <div className="form-field">
              <label htmlFor="login-email" className="form-label">
                Work Email
              </label>
              <div style={{ position: "relative" }}>
                <Mail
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
                  id="login-email"
                  type="email"
                  autoComplete="username"
                  className="form-input"
                  style={{ paddingLeft: 36 }}
                  placeholder="rep.test@khaatavoice.in"
                  value={email}
                  onChange={(e) => setEmail(e.target.value)}
                  disabled={submitting}
                  required
                />
              </div>
            </div>

            <div className="form-field">
              <label htmlFor="login-password" className="form-label">
                Password
              </label>
              <div style={{ position: "relative" }}>
                <Lock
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
                  id="login-password"
                  type="password"
                  autoComplete="current-password"
                  className="form-input"
                  style={{ paddingLeft: 36 }}
                  placeholder="Enter your password"
                  value={password}
                  onChange={(e) => setPassword(e.target.value)}
                  disabled={submitting}
                  required
                />
              </div>
            </div>

            <button
              type="submit"
              className="btn btn-primary"
              style={{ width: "100%", padding: "11px 16px", marginTop: 4 }}
              disabled={submitting}
            >
              {submitting ? "Signing in..." : "Sign In"}
            </button>
          </form>
        )}

        <div
          style={{
            marginTop: 20,
            paddingTop: 14,
            borderTop: "1px solid var(--color-border)",
            fontSize: "0.78rem",
            color: "var(--color-text-muted)",
          }}
        >
          Authenticated via Argon2id + short-lived JWT with server-side RBAC. All ledger balances and commits
          are enforced directly against live Odoo ERP.
        </div>
      </div>
    </div>
  );
};
