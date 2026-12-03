import {
  ArrowUpRight,
  CalendarClock,
  CheckCheck,
  ChevronRight,
  Clock3,
  Inbox,
  RefreshCw,
  Reply,
  ShieldCheck,
} from "lucide-react";
import { Link } from "react-router-dom";
import type { SystemHealth } from "../api/client";
import { oauthStartUrl } from "../api/client";
import { SectionHeading } from "../components/SectionHeading";
import { StatusIndicator } from "../components/StatusIndicator";
import { UnavailablePanel } from "../components/UnavailablePanel";

interface DashboardPageProps {
  health: SystemHealth;
  onRefresh: () => void;
  refreshing: boolean;
}

const metrics = [
  { label: "Total emails", icon: Inbox, note: "Waiting for Gmail sync" },
  { label: "Urgent", icon: ArrowUpRight, note: "Requires message data" },
  { label: "Needs a reply", icon: Reply, note: "Requires message data" },
  { label: "Upcoming deadlines", icon: CalendarClock, note: "Requires message data" },
];

function formatCheckedAt(date: Date | null) {
  if (!date) return "Not checked yet";
  return `Checked ${date.toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
  })}`;
}

export function DashboardPage({
  health,
  onRefresh,
  refreshing,
}: DashboardPageProps) {
  return (
    <>
      <SectionHeading
        eyebrow="YOUR COMMAND CENTER"
        title="Good to see you."
        description="A calmer view of what matters in your inbox."
        action={
          <button
            className="button button-quiet"
            type="button"
            onClick={onRefresh}
            disabled={refreshing}
          >
            <RefreshCw className={refreshing ? "spin" : ""} size={15} />
            Refresh status
          </button>
        }
      />

      <section className="welcome-banner">
        <div className="welcome-glow" aria-hidden="true" />
        <div className="welcome-copy">
          <span className="welcome-kicker"><span className="pulse-dot" /> YOUR PRIVATE INBOX, IN FOCUS</span>
          <h2>Make room for<br /><em>what matters.</em></h2>
          <p>
            MessageMind brings important messages, clear next steps, and real
            deadlines into one thoughtful view.
          </p>
          <a
            className="button button-primary"
            href={oauthStartUrl}
            target="_blank"
            rel="noreferrer"
          >
            Open Gmail setup
            <ArrowUpRight size={16} />
          </a>
          <span className="welcome-footnote">
            Google authorization · read-only access only
          </span>
        </div>
        <div className="welcome-visual" aria-hidden="true">
          <div className="visual-ring ring-outer" />
          <div className="visual-ring ring-inner" />
          <div className="visual-core"><Inbox size={31} strokeWidth={1.5} /></div>
          <div className="visual-chip chip-priority"><span className="mini-dot dot-amber" /> Priority, with context</div>
          <div className="visual-chip chip-deadline"><CalendarClock size={14} /> Deadlines, with evidence</div>
          <div className="visual-chip chip-private"><ShieldCheck size={14} /> Your data stays yours</div>
        </div>
      </section>

      <section className="metric-grid" aria-label="Inbox overview">
        {metrics.map(({ label, icon: Icon, note }) => (
          <article className="metric-card" key={label}>
            <div className="metric-card-top">
              <span className="metric-icon"><Icon size={17} /></span>
              <span className="metric-dash" aria-label="Unavailable">—</span>
            </div>
            <h3>{label}</h3>
            <p>{note}</p>
          </article>
        ))}
      </section>

      <div className="dashboard-grid">
        <section className="surface inbox-preview">
          <div className="surface-heading">
            <div>
              <span className="eyebrow">YOUR MAIL</span>
              <h2>Inbox overview</h2>
            </div>
            <Link className="text-link" to="/inbox">
              Open inbox <ChevronRight size={15} />
            </Link>
          </div>
          <UnavailablePanel
            compact
            title="Your inbox is waiting"
            description="MessageMind doesn't have a message-list API yet. No sample emails are shown."
          />
          <div className="preview-footer">
            <span><CheckCheck size={14} /> Gmail stays read-only</span>
            <span>Message data not connected</span>
          </div>
        </section>

        <section className="surface system-card">
          <div className="surface-heading">
            <div>
              <span className="eyebrow">LIVE CHECK</span>
              <h2>System status</h2>
            </div>
            <span className="system-pulse" aria-label="Status refreshes automatically" />
          </div>
          <div className="system-status-list">
            <div className="system-status-row">
              <span className="system-status-icon backend-icon"><span /></span>
              <span className="system-status-copy"><strong>FastAPI backend</strong><small>Application health endpoint</small></span>
              <StatusIndicator state={health.backend} />
            </div>
            <div className="system-status-row">
              <span className="system-status-icon database-icon"><span /></span>
              <span className="system-status-copy"><strong>PostgreSQL</strong><small>Database health endpoint</small></span>
              <StatusIndicator state={health.database} />
            </div>
            <div className="system-status-row">
              <span className="system-status-icon gmail-icon"><span /></span>
              <span className="system-status-copy"><strong>Gmail account</strong><small>Account status API not available</small></span>
              <span className="text-status">Not verified</span>
            </div>
          </div>
          <div className="system-card-footer">
            <span><Clock3 size={13} /> {formatCheckedAt(health.checkedAt)}</span>
            <span>Auto-check every 30 seconds</span>
          </div>
        </section>
      </div>

      <div className="lower-grid">
        <section className="surface lower-card">
          <div className="surface-heading">
            <div><span className="eyebrow">STAY AHEAD</span><h2>Upcoming deadlines</h2></div>
            <CalendarClock className="heading-decoration" size={18} />
          </div>
          <UnavailablePanel
            compact
            title="No deadline feed yet"
            description="Deadlines will appear here once messages and analysis are available through the API."
          />
        </section>
        <section className="surface lower-card">
          <div className="surface-heading">
            <div><span className="eyebrow">RECENTLY</span><h2>Activity</h2></div>
            <Clock3 className="heading-decoration" size={18} />
          </div>
          <UnavailablePanel
            compact
            title="Nothing to report"
            description="Recent sync and review activity aren't exposed by the backend yet."
          />
        </section>
      </div>
    </>
  );
}
