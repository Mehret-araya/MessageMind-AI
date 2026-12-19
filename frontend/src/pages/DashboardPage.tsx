import { useCallback, useEffect, useState } from "react";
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
import {
  fetchDashboardStats,
  fetchInboxMessages,
  oauthStartUrl,
  type ApiDataResult,
  type DashboardStats,
  type InboxPage,
  type SystemHealth,
} from "../api/client";
import { SectionHeading } from "../components/SectionHeading";
import { StatusIndicator } from "../components/StatusIndicator";

interface DashboardPageProps {
  health: SystemHealth;
  onRefresh: () => void;
  refreshing: boolean;
}

type LoadState<T> = { kind: "loading" } | ApiDataResult<T>;

function formatCheckedAt(date: Date | null) {
  if (!date) return "Not checked yet";
  return `Checked ${date.toLocaleTimeString([], {
    hour: "numeric",
    minute: "2-digit",
  })}`;
}

function formatDate(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "Date unavailable"
    : date.toLocaleDateString([], { month: "short", day: "numeric", year: "numeric" });
}

function DataAccessMessage({ message }: { message: string }) {
  return (
    <div className="data-state" role="status">
      <p>{message}</p>
      <a className="button button-secondary" href={oauthStartUrl}>
        Connect in this browser
      </a>
    </div>
  );
}

export function DashboardPage({
  health,
  onRefresh,
  refreshing,
}: DashboardPageProps) {
  const [stats, setStats] = useState<LoadState<DashboardStats>>({ kind: "loading" });
  const [preview, setPreview] = useState<LoadState<InboxPage>>({ kind: "loading" });

  const loadDashboard = useCallback(async (signal?: AbortSignal) => {
    setStats({ kind: "loading" });
    setPreview({ kind: "loading" });
    const [statsResult, inboxResult] = await Promise.all([
      fetchDashboardStats(signal),
      fetchInboxMessages({ limit: 5, offset: 0 }, signal),
    ]);
    if (!signal?.aborted) {
      setStats(statsResult);
      setPreview(inboxResult);
    }
  }, []);

  useEffect(() => {
    const controller = new AbortController();
    void loadDashboard(controller.signal);
    return () => controller.abort();
  }, [loadDashboard]);

  const refresh = () => {
    onRefresh();
    void loadDashboard();
  };

  const metricItems = stats.kind === "ready"
    ? [
        { label: "Total emails", value: stats.data.totalMessages, icon: Inbox, note: `${stats.data.uniqueThreads} conversations` },
        { label: "Urgent", value: stats.data.urgentMessages, icon: ArrowUpRight, note: "Needs attention" },
        { label: "Needs a reply", value: stats.data.needsReply, icon: Reply, note: "Still open" },
        { label: "Upcoming deadlines", value: stats.data.upcomingDeadlines, icon: CalendarClock, note: "Evidence-backed" },
        { label: "Classified", value: stats.data.classifiedMessages, icon: CheckCheck, note: `${stats.data.unclassifiedMessages} unclassified` },
        { label: "Unread", value: stats.data.unreadMessages, icon: Inbox, note: "Read-only Gmail state" },
      ]
    : [];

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
            onClick={refresh}
            disabled={refreshing || stats.kind === "loading"}
          >
            <RefreshCw className={refreshing || stats.kind === "loading" ? "spin" : ""} size={15} />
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
          <a className="button button-primary" href={oauthStartUrl}>
            Authorize Gmail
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
        {stats.kind === "ready" && metricItems.map(({ label, value, icon: Icon, note }) => (
          <article className="metric-card" key={label}>
            <div className="metric-card-top">
              <span className="metric-icon"><Icon size={17} /></span>
              <span className="metric-value">{value.toLocaleString()}</span>
            </div>
            <h3>{label}</h3>
            <p>{note}</p>
          </article>
        ))}
        {stats.kind === "loading" && <p className="data-state" role="status">Loading inbox statistics…</p>}
        {stats.kind === "session_required" && (
          <DataAccessMessage message="Your browser session expired. Connect Gmail in this browser to view your statistics." />
        )}
        {stats.kind === "error" && <p className="data-state" role="alert">{stats.message}</p>}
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
          {preview.kind === "loading" ? (
            <p className="data-state" role="status">Loading recent messages…</p>
          ) : preview.kind === "session_required" ? (
            <p className="data-state">Connect Gmail in this browser to view messages.</p>
          ) : preview.kind === "error" ? (
            <p className="data-state" role="alert">{preview.message}</p>
          ) : preview.data.items.length === 0 ? (
            <p className="data-state">No messages match the current inbox.</p>
          ) : (
            <ul className="dashboard-message-list">
              {preview.data.items.map((message) => (
                <li key={message.id}>
                  <span className="dashboard-message-copy">
                    <strong>{message.subject || "(No subject)"}</strong>
                    <small>{message.sender} · {formatDate(message.receivedAt)}</small>
                  </span>
                  <span className={`priority-label priority-label-${(message.urgency || "normal").toLowerCase()}`}>
                    {message.urgency || "Unclassified"}
                  </span>
                </li>
              ))}
            </ul>
          )}
          <div className="preview-footer">
            <span><CheckCheck size={14} /> Gmail stays read-only</span>
            <span>Message content stays private</span>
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
              <span className="system-status-copy"><strong>Gmail account</strong><small>Authenticated sync status</small></span>
              {stats.kind === "session_required"
                ? <span className="text-status">Reconnect required</span>
                : <span className="text-status">Read-only</span>}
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
          <p className="data-state">
            {stats.kind === "ready"
              ? `${stats.data.upcomingDeadlines.toLocaleString()} upcoming deadlines across your messages.`
              : "Deadline statistics are loading."}
          </p>
        </section>
        <section className="surface lower-card">
          <div className="surface-heading">
            <div><span className="eyebrow">RECENTLY</span><h2>Activity</h2></div>
            <Clock3 className="heading-decoration" size={18} />
          </div>
          <p className="data-state">Recent activity is not available yet.</p>
        </section>
      </div>
    </>
  );
}
