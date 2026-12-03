import { ArrowUpRight, Database, KeyRound, LockKeyhole, Shield, ShieldCheck } from "lucide-react";
import { oauthStartUrl, type SystemHealth } from "../api/client";
import { SectionHeading } from "../components/SectionHeading";
import { StatusIndicator } from "../components/StatusIndicator";

interface SettingsPageProps {
  health: SystemHealth;
}

export function SettingsPage({ health }: SettingsPageProps) {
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
            <span>The backend doesn't expose a Gmail account status endpoint.</span>
          </div>
          <span className="text-status">Not verified</span>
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
            <span>Gmail synchronization has not been implemented.</span>
          </div>
          <span className="text-status">Unavailable</span>
        </div>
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
          <div><strong>Data controls unavailable</strong><span>The backend has no retention or delete-data controls yet.</span></div>
          <span className="rule-state rule-state-muted">Not built</span>
        </div>
      </section>
    </>
  );
}
