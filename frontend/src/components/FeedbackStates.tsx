import React from "react";
import { AlertCircle, CheckCircle2, Inbox } from "lucide-react";

export const LoadingState: React.FC<{ message?: string }> = ({ message = "Loading live data..." }) => (
  <div className="state-box" role="status" aria-live="polite">
    <div className="spinner" />
    <div>{message}</div>
  </div>
);

export const EmptyState: React.FC<{
  title: string;
  description?: string;
  action?: React.ReactNode;
}> = ({ title, description, action }) => (
  <div className="state-box">
    <Inbox size={32} style={{ marginBottom: 8, opacity: 0.55 }} />
    <div style={{ fontWeight: 700, color: "var(--color-text)", marginBottom: 4 }}>{title}</div>
    {description && <div style={{ fontSize: "0.88rem", marginBottom: action ? 14 : 0 }}>{description}</div>}
    {action}
  </div>
);

export const ErrorBanner: React.FC<{ message: string; onRetry?: () => void }> = ({ message, onRetry }) => (
  <div className="alert alert-error" role="alert">
    <AlertCircle size={18} style={{ flexShrink: 0, marginTop: 2 }} />
    <div style={{ flex: 1 }}>{message}</div>
    {onRetry && (
      <button type="button" className="btn btn-secondary btn-sm" onClick={onRetry}>
        Retry
      </button>
    )}
  </div>
);

export const SuccessBanner: React.FC<{ message: string }> = ({ message }) => (
  <div className="alert alert-success" role="status">
    <CheckCircle2 size={18} style={{ flexShrink: 0, marginTop: 2 }} />
    <div>{message}</div>
  </div>
);
