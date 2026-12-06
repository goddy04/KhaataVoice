import React from "react";

type Variant = "success" | "warning" | "danger" | "info" | "purple" | "neutral";

const STATUS_VARIANT_MAP: Record<string, Variant> = {
  ACTIVE: "success",
  COMPLETED: "success",
  ALLOWED: "success",
  APPROVED: "success",
  CONFIRMED: "info",
  GCP_LIVE: "success",
  LIVE_ODOO_ERP: "success",
  MEASURED: "success",

  AWAITING_CONFIRMATION: "warning",
  AWAITING_MANAGER_APPROVAL: "warning",
  PENDING: "warning",
  MIXED: "info",
  ESTIMATED: "warning",
  SQLITE_TEST: "warning",
  VALIDATED: "info",
  DRAFT: "neutral",
  COMMITTING: "purple",

  CREDIT_HOLD: "danger",
  RESTRICTED: "danger",
  BLOCKED: "danger",
  REJECTED: "danger",
  FAILED: "danger",
  INVALIDATED: "danger",
  EXPIRED: "danger",
  UNCONFIGURED: "danger",
  CANCELLED: "neutral",
  INACTIVE: "neutral",
};

interface StatusBadgeProps {
  value: string;
  label?: string;
  variant?: Variant;
}

export const StatusBadge: React.FC<StatusBadgeProps> = ({ value, label, variant }) => {
  const resolvedVariant = variant ?? STATUS_VARIANT_MAP[value] ?? "neutral";
  const text = label ?? value.replace(/_/g, " ");
  return <span className={`badge badge-${resolvedVariant}`}>{text}</span>;
};
