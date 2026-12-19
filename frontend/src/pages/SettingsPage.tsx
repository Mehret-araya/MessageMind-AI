import { useCallback, useEffect, useState } from "react";
import {
  ArrowUpRight,
  Database,
  KeyRound,
  LockKeyhole,
  RefreshCw,
  Shield,
  ShieldCheck,
} from "lucide-react";
import {
  fetchGoogleSyncStatus,
  oauthStartUrl,
  requestGoogleSync,
  type GoogleSyncStatus,
  type GoogleSyncStatusResult,
  type SystemHealth,
} from "../api/client";
import { SectionHeading } from "../components/SectionHeading";
import { StatusIndicator } from "../components/StatusIndicator";

interface SettingsPageProps {
  health: SystemHealth;
}

function formatSyncTime(value: string | null) {
  if (!value) return "Not yet";
  const timestamp = new Date(value);
  return Number.isNaN(timestamp.getTime())
    ? "Unavailable"
    : timestamp.toLocaleString();
}

const SYNC_ERROR_MESSAGES: Record<string, string> = {
  gmail_api_disabled:
    "Enable the Gmail API in the Google Cloud project used by this app.",
  gmail_insufficient_permissions:
    "Gmail rejected the read-only permission. Reconnect the account to grant Gmail read-only access.",
  gmail_api_rate_limited:
    "Google reported a Gmail API rate or quota limit.",
  gmail_api_server_error:
    "Google's Gmail API returned a server error. The sync worker will retry.",
  gmail_api_rejected:
    "Gmail rejected the request for an unclassified reason. Check the sanitized backend diagnostic.",
};

function SyncDetails({ data }: { data: GoogleSyncStatus }) {
  if (data.status === "not_connected") {
    return <span className="text-status">Not connected</span>;
  }
  return (
    <span className="text-status">
      {data.initialBackfillCompleted
        ? `Connected · ${data.status}`
        : `Connected · initial backfill ${data.status}`}
    </span>
  );
}

export function SettingsPage({ health }: SettingsPageProps) {
  const [syncResult, setSyncResult] = useState<GoogleSyncStatusResult>({
    kind: "error",
    message: "Checking Gmail connection.",
  });
  const [refreshing, setRefreshing] = useState(false);
  const [queueError, setQueueError] = useState<string | null>(null);

  const refreshSyncStatus = useCallback(async (signal?: AbortSignal) => {
    setRefreshing(true);
    try {
      const result = await fetchGoogleSyncStatus(signal);
      if (!signal?.aborted) setSyncResult(result);
    } catch (error) {
      if (!(error instanceof DOMException && error.name === "AbortError")) {
        setSyncResult({
          kind: "error",
          message: "Unable to load Gmail sync status.",
        });
      }
    } finally {
      if (!signal?.aborted) setRefreshing(false);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void refreshSyncStatus(controller.signal);
    const timer = window.setInterval(() => {
      void refreshSyncStatus();
    }, 30_000);
    return () => {
      controller.abort();
      window.clearInterval(timer);
    };
  }, [refreshSyncStatus]);

  async function queueSync() {
    setQueueError(null);
    try {
      await requestGoogleSync();
      await refreshSyncStatus();
    } catch (error) {
      setQueueError(
        error instanceof Error
          ? error.message
          : "Unable to queue Gmail synchronization.",
      );
    }
  }

  const hasConnectedAccount =
    syncResult.kind === "ready" && syncResult.data.status !== "not_connected";

  return (
    <>
      <SectionHeading
        eyebrow="PREFERENCES & PRIVACY"
        title="Settings"
        description="Understand how MessageMind protects your account and data."
      />

      <section className="surface settings-section">
        <div className="settings-section-heading">
          <span className="settings-icon"><KeyRound size={17} /></span>
          <div><h2>Gmail connection</h2><p>Read-only access to your primary Gmail account.</p></div>
        </div>
        <div className="settings-row">
          <div className="settings-row-copy">
            <strong>Account status</strong>
            <span>Verified by the authenticated sync-status endpoint.</span>
          </div>
          {syncResult.kind === "ready" ? (
            <SyncDetails data={syncResult.data} />
          ) : syncResult.kind === "session_required" ? (
            <span className="text-status">Connect in this browser</span>
          ) : (
            <span className="text-status">
              {syncResult.kind === "error"
                ? syncResult.message
                : "Checking"}
            </span>
          )}
        </div>
        <div className="settings-row">
          <div className="settings-row-copy">
            <strong>Google OAuth</strong>
            <span>Authorization requests only the Gmail read-only scope.</span>
          </div>
          <a
            className="button button-secondary"
            href={oauthStartUrl}
            target="_blank"
            rel="noreferrer"
          >
            Open authorization <ArrowUpRight size={15} />
          </a>
        </div>
        <div className="settings-row">
          <div className="settings-row-copy">
            <strong>Last synchronization</strong>
            <span>
              {syncResult.kind === "ready"
                ? `Last successful sync: ${formatSyncTime(syncResult.data.lastSuccessfulSyncAt)}`
                : "Available after connecting Gmail in this browser."}
            </span>
          </div>
          <div className="settings-actions">
            <button
              className="button button-quiet"
              type="button"
              onClick={() => void refreshSyncStatus()}
              disabled={refreshing}
            >
              <RefreshCw className={refreshing ? "spin" : ""} size={15} />
              Refresh
            </button>
            <button
              className="button button-secondary"
              type="button"
              onClick={() => void queueSync()}
              disabled={!hasConnectedAccount || refreshing}
            >
              Sync now
            </button>
          </div>
        </div>
        {syncResult.kind === "ready" &&
          syncResult.data.lastError && (
            <p className="settings-error">
              {SYNC_ERROR_MESSAGES[syncResult.data.lastError] ??
                "Latest sync needs attention. Check the sanitized backend diagnostic."}
            </p>
          )}
        {queueError && <p className="settings-error">{queueError}</p>}
      </section>

      <section className="surface settings-section">
        <div className="settings-section-heading">
          <span className="settings-icon settings-icon-teal"><Database size={17} /></span>
          <div><h2>Application services</h2><p>Live status from the existing FastAPI health routes.</p></div>
        </div>
        <div className="settings-row">
          <div className="settings-row-copy">
            <strong>FastAPI backend</strong><span>GET /health</span>
          </div>
          <StatusIndicator state={health.backend} />
        </div>
        <div className="settings-row">
          <div className="settings-row-copy">
            <strong>PostgreSQL database</strong><span>GET /health/database · SELECT 1</span>
          </div>
          <StatusIndicator state={health.database} />
        </div>
      </section>

      <section className="surface settings-section privacy-settings">
        <div className="settings-section-heading">
          <span className="settings-icon settings-icon-purple"><ShieldCheck size={17} /></span>
          <div><h2>Privacy & data</h2><p>Project policies currently configured for v1.</p></div>
        </div>
        <div className="privacy-rule">
          <span className="rule-check"><Shield size={15} /></span>
          <div><strong>Gmail access is read-only</strong><span>No sending, replying, archiving, labeling, or read-state changes.</span></div>
          <span className="rule-state">Policy</span>
        </div>
        <div className="privacy-rule">
          <span className="rule-check"><LockKeyhole size={15} /></span>
          <div><strong>External AI is not enabled</strong><span>No provider is approved. The monthly API budget is $0.</span></div>
          <span className="rule-state">Blocked</span>
        </div>
        <div className="privacy-rule">
          <span className="rule-check"><Database size={15} /></span>
          <div><strong>Data deletion requires explicit confirmation</strong><span>The API supports permanent local-data deletion; this screen does not initiate destructive actions.</span></div>
          <span className="rule-state">Available</span>
        </div>
      </section>
    </>
  );
}
