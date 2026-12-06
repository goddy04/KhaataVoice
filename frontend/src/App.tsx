import React from "react";
import { BrowserRouter, Navigate, Route, Routes, useLocation } from "react-router-dom";
import { AppShell } from "./components/AppShell";
import { LoadingState } from "./components/FeedbackStates";
import { AuthProvider, useAuth } from "./context/AuthContext";
import { AdminPage } from "./pages/AdminPage";
import { ApprovalsPage } from "./pages/ApprovalsPage";
import { AuditPage } from "./pages/AuditPage";
import { DashboardPage } from "./pages/DashboardPage";
import { EconomicsPage } from "./pages/EconomicsPage";
import { LoginPage } from "./pages/LoginPage";
import { NewTransactionPage } from "./pages/NewTransactionPage";
import { RetailerDetailPage } from "./pages/RetailerDetailPage";
import { RetailersPage } from "./pages/RetailersPage";
import { TransactionReviewPage } from "./pages/TransactionReviewPage";
import { TransactionsPage } from "./pages/TransactionsPage";
import { VoiceAssistantPage } from "./pages/VoiceAssistantPage";

const ProtectedRoute: React.FC<{ children: React.ReactNode }> = ({ children }) => {
  const { user, loading } = useAuth();
  const location = useLocation();

  if (loading) {
    return (
      <div style={{ minHeight: "100vh", display: "flex", alignItems: "center", justifyContent: "center" }}>
        <LoadingState message="Restoring secure KhaataVoice session..." />
      </div>
    );
  }

  if (!user) {
    return <Navigate to="/login" state={{ from: location.pathname }} replace />;
  }

  return <>{children}</>;
};

export const AppRoutes: React.FC = () => (
  <Routes>
    <Route path="/login" element={<LoginPage />} />
    <Route
      element={
        <ProtectedRoute>
          <AppShell />
        </ProtectedRoute>
      }
    >
      <Route path="/dashboard" element={<DashboardPage />} />
      <Route path="/voice" element={<VoiceAssistantPage />} />
      <Route path="/retailers" element={<RetailersPage />} />
      <Route path="/retailers/:retailerId" element={<RetailerDetailPage />} />
      <Route path="/transactions" element={<TransactionsPage />} />
      <Route path="/transactions/new" element={<NewTransactionPage />} />
      <Route path="/transactions/:transactionId" element={<TransactionReviewPage />} />
      <Route path="/approvals" element={<ApprovalsPage />} />
      <Route path="/economics" element={<EconomicsPage />} />
      <Route path="/audit" element={<AuditPage />} />
      <Route path="/admin" element={<AdminPage />} />
      <Route path="/" element={<Navigate to="/dashboard" replace />} />
    </Route>
    <Route path="*" element={<Navigate to="/dashboard" replace />} />
  </Routes>
);

export const App: React.FC = () => (
  <BrowserRouter>
    <AuthProvider>
      <AppRoutes />
    </AuthProvider>
  </BrowserRouter>
);

export default App;
