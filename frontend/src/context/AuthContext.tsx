import React, { createContext, useCallback, useContext, useEffect, useMemo, useState } from "react";
import { api, getStoredToken, registerUnauthorizedHandler, setStoredToken } from "../api/client";
import type { SystemStatusResponse, UserPublicProfile } from "../types/api";

interface AuthContextValue {
  user: UserPublicProfile | null;
  systemStatus: SystemStatusResponse | null;
  loading: boolean;
  login: (email: string, password: string) => Promise<UserPublicProfile>;
  quickLogin: (userId: string) => Promise<UserPublicProfile>;
  logout: () => Promise<void>;
  hasPermission: (permission: string) => boolean;
  refreshSystemStatus: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

export const AuthProvider: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const [user, setUser] = useState<UserPublicProfile | null>(null);
  const [systemStatus, setSystemStatus] = useState<SystemStatusResponse | null>(null);
  const [loading, setLoading] = useState<boolean>(true);

  const refreshSystemStatus = useCallback(async () => {
    try {
      const status = await api.system.status();
      setSystemStatus(status);
    } catch {
      // Non-fatal: UI still renders with degraded indicator
    }
  }, []);

  useEffect(() => {
    registerUnauthorizedHandler(() => {
      setStoredToken(null);
      setUser(null);
    });
    return () => registerUnauthorizedHandler(null);
  }, []);

  useEffect(() => {
    let active = true;
    async function bootstrap() {
      await refreshSystemStatus();
      const token = getStoredToken();
      if (!token) {
        if (active) setLoading(false);
        return;
      }
      try {
        const profile = await api.auth.me();
        if (active) setUser(profile);
      } catch {
        setStoredToken(null);
        if (active) setUser(null);
      } finally {
        if (active) setLoading(false);
      }
    }
    bootstrap();
    return () => {
      active = false;
    };
  }, [refreshSystemStatus]);

  const login = useCallback(async (email: string, password: string) => {
    const res = await api.auth.login(email, password);
    setStoredToken(res.access_token);
    setUser(res.user);
    return res.user;
  }, []);

  const quickLogin = useCallback(async (userId: string) => {
    const res = await api.auth.quickLogin(userId);
    setStoredToken(res.access_token);
    setUser(res.user);
    return res.user;
  }, []);

  const logout = useCallback(async () => {
    try {
      if (getStoredToken()) {
        await api.auth.logout();
      }
    } catch {
      // Proceed with local session clear even if server token already expired
    } finally {
      setStoredToken(null);
      setUser(null);
    }
  }, []);

  const hasPermission = useCallback(
    (permission: string) => Boolean(user?.permissions.includes(permission)),
    [user]
  );

  const value = useMemo<AuthContextValue>(
    () => ({
      user,
      systemStatus,
      loading,
      login,
      quickLogin,
      logout,
      hasPermission,
      refreshSystemStatus,
    }),
    [user, systemStatus, loading, login, quickLogin, logout, hasPermission, refreshSystemStatus]
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
};

export function useAuth(): AuthContextValue {
  const ctx = useContext(AuthContext);
  if (!ctx) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return ctx;
}
