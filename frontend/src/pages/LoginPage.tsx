import React, { useState } from "react";
import { Navigate, useLocation, useNavigate } from "react-router-dom";
import { Lock, Mail, Mic } from "lucide-react";
import { ApiError } from "../api/client";
import { ErrorBanner } from "../components/FeedbackStates";
import { StatusBadge } from "../components/StatusBadge";
import { useAuth } from "../context/AuthContext";

export const LoginPage: React.FC = () => {
  const { user, systemStatus, login } = useAuth();
  const navigate = useNavigate();
  const location = useLocation();
  const from = (location.state as { from?: string } | null)?.from || "/dashboard";

  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [submitting, setSubmitting] = useState(false);
  const [error, setError] = useState<string | null>(null);

  if (user) {
    return <Navigate to={from} replace />;
  }

  const handleSubmit = async (e: React.FormEvent) => {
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

  return (
    <div className="login-shell">
      <div className="login-card">
        <div className="row-gap" style={{ marginBottom: 18 }}>
          <div className="sidebar-logo" style={{ width: 42, height: 42 }}>
            <Mic size={22} />
          </div>
          <div>
            <h1 style={{ margin: 0, fontSize: "1.35rem", fontWeight: 800 }}>KhaataVoice</h1>
            <div style={{ fontSize: "0.84rem", color: "var(--color-text-secondary)" }}>
              FMCG Field Distribution Voice & ERP Platform
            </div>
          </div>
        </div>

        {(persistenceMode || erpMode) && (
          <div className="row-gap" style={{ marginBottom: 18 }}>
            {persistenceMode && <StatusBadge value={persistenceMode} label={`DB: ${persistenceMode}`} />}
            {erpMode && <StatusBadge value={erpMode} label={`ERP: ${erpMode}`} />}
          </div>
        )}

        {error && (
          <div style={{ marginBottom: 16 }}>
            <ErrorBanner message={error} />
          </div>
        )}

        <form onSubmit={handleSubmit} className="form-stack" noValidate>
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
