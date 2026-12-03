import { useCallback, useEffect, useState } from "react";
import { Navigate, Route, Routes } from "react-router-dom";
import {
  fetchSystemHealth,
  initialSystemHealth,
  type SystemHealth,
} from "./api/client";
import { AppShell } from "./components/AppShell";
import { DashboardPage } from "./pages/DashboardPage";
import { InboxPage } from "./pages/InboxPage";
import { SettingsPage } from "./pages/SettingsPage";
import { VipSendersPage } from "./pages/VipSendersPage";

export function App() {
  const [health, setHealth] = useState<SystemHealth>(initialSystemHealth);
  const [refreshing, setRefreshing] = useState(true);

  const refreshHealth = useCallback(async (signal?: AbortSignal) => {
    setRefreshing(true);
    const controller = signal ? null : new AbortController();
    try {
      const result = await fetchSystemHealth(signal ?? controller!.signal);
      if (signal?.aborted) return;
      setHealth(result);
    } finally {
      if (!signal?.aborted) setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void refreshHealth(controller.signal);
    const timer = window.setInterval(() => {
      void refreshHealth();
    }, 30_000);

    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [refreshHealth]);

  return (
    <Routes>
      <Route element={<AppShell health={health} />}>
        <Route
          index
          element={
            <DashboardPage
              health={health}
              onRefresh={() => void refreshHealth()}
              refreshing={refreshing}
            />
          }
        />
        <Route path="/inbox" element={<InboxPage />} />
        <Route path="/vip-senders" element={<VipSendersPage />} />
        <Route path="/settings" element={<SettingsPage health={health} />} />
        <Route path="*" element={<Navigate to="/" replace />} />
      </Route>
    </Routes>
  );
}
