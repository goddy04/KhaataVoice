import React, { useCallback, useEffect, useState } from "react";
import { NavLink, Outlet, useNavigate } from "react-router-dom";
import {
  BarChart3,
  Bell,
  CheckSquare,
  FileSearch,
  FileText,
  LayoutDashboard,
  LogOut,
  Menu,
  Mic,
  PlusCircle,
  Settings,
  Store,
  X,
} from "lucide-react";
import { api, formatDateTime } from "../api/client";
import { useAuth } from "../context/AuthContext";
import type { NotificationItem } from "../types/api";
import { StatusBadge } from "./StatusBadge";

export const AppShell: React.FC = () => {
  const { user, systemStatus, logout, hasPermission } = useAuth();
  const navigate = useNavigate();
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [notifOpen, setNotifOpen] = useState(false);
  const [notifications, setNotifications] = useState<NotificationItem[]>([]);
  const [unreadCount, setUnreadCount] = useState(0);

  const loadNotifications = useCallback(async () => {
    try {
      const res = await api.notifications.list();
      setNotifications(res.notifications);
      setUnreadCount(res.unread_count);
    } catch {
      // Non-fatal
    }
  }, []);

  useEffect(() => {
    loadNotifications();
  }, [loadNotifications]);

  const handleMarkRead = async (id: string) => {
    try {
      await api.notifications.markRead(id);
      setNotifications((prev) => prev.map((n) => (n.id === id ? { ...n, read: true } : n)));
      setUnreadCount((c) => Math.max(0, c - 1));
    } catch {
      // Ignore
    }
  };

  const handleLogout = async () => {
    await logout();
    navigate("/login", { replace: true });
  };

  const canCreateDraft = hasPermission("transaction:create:draft");
  const canUseVoice = hasPermission("agent:session:use");
  const canViewApprovals =
    hasPermission("approval:read:assigned") || hasPermission("approval:read:distributor");
  const canViewAnalytics = hasPermission("analytics:read:summary");
  const canViewAudit = hasPermission("audit:read");
  const canViewAdmin = hasPermission("admin:users:manage") || hasPermission("admin:policies:manage");
  const persistenceMode = systemStatus?.persistence?.persistence_mode ?? systemStatus?.config?.persistence_mode;
  const erpMode = systemStatus?.erp?.integration_mode;

  return (
    <div className="app-layout">
      {sidebarOpen && <div className="sidebar-backdrop" onClick={() => setSidebarOpen(false)} />}

      <aside className={`sidebar ${sidebarOpen ? "open" : ""}`} aria-label="Main navigation">
        <div className="sidebar-brand">
          <div className="sidebar-logo" aria-hidden="true">
            <Mic size={19} />
          </div>
          <div>
            <h1>KhaataVoice</h1>
            <span>Field Distribution ERP</span>
          </div>
        </div>

        <nav className="sidebar-nav">
          <NavLink
            to="/dashboard"
            className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
            onClick={() => setSidebarOpen(false)}
          >
            <LayoutDashboard size={18} />
            Dashboard
          </NavLink>

          {canUseVoice && (
            <NavLink
              to="/voice"
              className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
              onClick={() => setSidebarOpen(false)}
            >
              <Mic size={18} />
              Voice Assistant
            </NavLink>
          )}

          <NavLink
            to="/retailers"
            className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
            onClick={() => setSidebarOpen(false)}
          >
            <Store size={18} />
            Retailers & Ledgers
          </NavLink>

          <NavLink
            to="/transactions"
            end
            className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
            onClick={() => setSidebarOpen(false)}
          >
            <FileText size={18} />
            Transactions
          </NavLink>

          {canCreateDraft && (
            <NavLink
              to="/transactions/new"
              className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
              onClick={() => setSidebarOpen(false)}
            >
              <PlusCircle size={18} />
              New Transaction
            </NavLink>
          )}

          {canViewApprovals && (
            <NavLink
              to="/approvals"
              className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
              onClick={() => setSidebarOpen(false)}
            >
              <CheckSquare size={18} />
              HITL Approvals
            </NavLink>
          )}

          {canViewAnalytics && (
            <NavLink
              to="/economics"
              className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
              onClick={() => setSidebarOpen(false)}
            >
              <BarChart3 size={18} />
              Unit Economics
            </NavLink>
          )}

          {canViewAudit && (
            <NavLink
              to="/audit"
              className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
              onClick={() => setSidebarOpen(false)}
            >
              <FileSearch size={18} />
              Audit Trail
            </NavLink>
          )}

          {canViewAdmin && (
            <NavLink
              to="/admin"
              className={({ isActive }) => `nav-link ${isActive ? "active" : ""}`}
              onClick={() => setSidebarOpen(false)}
            >
              <Settings size={18} />
              Admin Console
            </NavLink>
          )}
        </nav>

        <div className="sidebar-footer">
          <div className="sidebar-user-name">{user?.name}</div>
          <div className="sidebar-user-meta">
            {user?.role.replace(/_/g, " ")} · {user?.assigned_distributor}
          </div>
          <button
            type="button"
            className="btn btn-secondary btn-sm"
            style={{ width: "100%" }}
            onClick={handleLogout}
          >
            <LogOut size={15} />
            Sign Out
          </button>
        </div>
      </aside>

      <div className="main-area">
        <header className="topbar">
          <div className="topbar-left">
            <button
              type="button"
              className="btn btn-ghost mobile-menu-btn"
              aria-label="Toggle navigation menu"
              onClick={() => setSidebarOpen((o) => !o)}
            >
              {sidebarOpen ? <X size={20} /> : <Menu size={20} />}
            </button>
            <span style={{ fontWeight: 700, fontSize: "0.95rem" }}>
              {user?.assigned_distributor ? `Distributor: ${user.assigned_distributor}` : "KhaataVoice"}
            </span>
          </div>

          <div className="topbar-right">
            {persistenceMode && (
              <StatusBadge value={persistenceMode} label={`DB: ${persistenceMode}`} />
            )}
            {erpMode && (
              <StatusBadge value={erpMode} label={`ERP: ${erpMode}`} />
            )}

            <div className="notif-wrap">
              <button
                type="button"
                className="btn btn-ghost"
                aria-label="Notifications"
                onClick={() => {
                  const next = !notifOpen;
                  setNotifOpen(next);
                  if (next) loadNotifications();
                }}
              >
                <Bell size={18} />
                {unreadCount > 0 && <span className="notif-dot">{unreadCount}</span>}
              </button>

              {notifOpen && (
                <div className="notif-popover" role="dialog" aria-label="Notifications panel">
                  <div className="row-between" style={{ marginBottom: 10 }}>
                    <strong style={{ fontSize: "0.9rem" }}>Notifications ({unreadCount} unread)</strong>
                    <button
                      type="button"
                      className="btn btn-ghost btn-sm"
                      onClick={() => setNotifOpen(false)}
                    >
                      Close
                    </button>
                  </div>
                  {notifications.length === 0 ? (
                    <div style={{ color: "var(--color-text-muted)", fontSize: "0.84rem", padding: "12px 4px" }}>
                      No notifications yet.
                    </div>
                  ) : (
                    notifications.map((n) => (
                      <div key={n.id} className={`notif-item ${n.read ? "" : "unread"}`}>
                        <div className="row-between">
                          <strong>{n.title}</strong>
                          {!n.read && (
                            <button
                              type="button"
                              className="btn btn-ghost btn-sm"
                              onClick={() => handleMarkRead(n.id)}
                            >
                              Mark read
                            </button>
                          )}
                        </div>
                        <div style={{ color: "var(--color-text-secondary)", marginTop: 3 }}>{n.message}</div>
                        <div style={{ fontSize: "0.74rem", color: "var(--color-text-muted)", marginTop: 4 }}>
                          {formatDateTime(n.created_at)}
                        </div>
                      </div>
                    ))
                  )}
                </div>
              )}
            </div>
          </div>
        </header>

        <main className="page-content">
          <Outlet />
        </main>
      </div>
    </div>
  );
};
