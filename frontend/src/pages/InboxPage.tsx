import { useCallback, useEffect, useState } from "react";
import { Filter, Search } from "lucide-react";
import {
  fetchInboxMessages,
  oauthStartUrl,
  type ApiDataResult,
  type InboxPage as InboxPageData,
  type InboxQuery,
} from "../api/client";
import { SectionHeading } from "../components/SectionHeading";

const PAGE_SIZE = 25;
type LoadState<T> = { kind: "loading" } | ApiDataResult<T>;

function formatReceivedAt(value: string) {
  const date = new Date(value);
  return Number.isNaN(date.getTime())
    ? "Date unavailable"
    : date.toLocaleString([], {
        month: "short",
        day: "numeric",
        year: "numeric",
        hour: "numeric",
        minute: "2-digit",
      });
}

export function InboxPage() {
  const [priority, setPriority] = useState<InboxQuery["priority"]>();
  const [responseRequirement, setResponseRequirement] =
    useState<InboxQuery["responseRequirement"]>();
  const [replyStatus, setReplyStatus] = useState<InboxQuery["replyStatus"]>();
  const [unread, setUnread] = useState(false);
  const [searchInput, setSearchInput] = useState("");
  const [search, setSearch] = useState("");
  const [offset, setOffset] = useState(0);
  const [result, setResult] = useState<LoadState<InboxPageData>>({ kind: "loading" });
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const timer = window.setTimeout(() => {
      setSearch(searchInput.trim());
      setOffset(0);
    }, 250);
    return () => window.clearTimeout(timer);
  }, [searchInput]);

  const loadPage = useCallback(async (signal: AbortSignal) => {
    setResult({ kind: "loading" });
    const query: InboxQuery = {
      limit: PAGE_SIZE,
      offset,
      ...(priority ? { priority } : {}),
      ...(responseRequirement ? { responseRequirement } : {}),
      ...(replyStatus ? { replyStatus } : {}),
      ...(unread ? { unread: true } : {}),
      ...(search ? { q: search } : {}),
    };
    const response = await fetchInboxMessages(query, signal);
    if (!signal.aborted) setResult(response);
  }, [offset, priority, replyStatus, responseRequirement, search, unread]);

  useEffect(() => {
    const controller = new AbortController();
    void loadPage(controller.signal);
    return () => controller.abort();
  }, [loadPage, reload]);

  const setFilter = (update: () => void) => {
    update();
    setOffset(0);
  };

  const currentPage = Math.floor(offset / PAGE_SIZE) + 1;
  const totalPages = result.kind === "ready"
    ? Math.max(1, Math.ceil(result.data.total / PAGE_SIZE))
    : 1;

  return (
    <>
      <SectionHeading
        eyebrow="YOUR MESSAGES"
        title="Inbox"
        description="A focused view of messages that need your attention."
      />
      <section className="surface inbox-workspace" aria-label="Inbox messages">
        <div className="inbox-toolbar">
          <label className="search-field">
            <Search size={16} />
            <input
              type="search"
              placeholder="Search sender or subject"
              aria-label="Search your inbox"
              value={searchInput}
              onChange={(event) => setSearchInput(event.currentTarget.value)}
            />
          </label>
          <label className="inbox-select-label">
            <span className="sr-only">Response requirement</span>
            <select
              aria-label="Response requirement"
              value={responseRequirement ?? ""}
              onChange={(event) => setFilter(() => setResponseRequirement(
                (event.currentTarget.value || undefined) as InboxQuery["responseRequirement"],
              ))}
            >
              <option value="">Any response</option>
              <option value="Required">Required</option>
              <option value="Not required">Not required</option>
              <option value="Unclear">Unclear</option>
            </select>
          </label>
          <label className="unread-filter">
            <input
              type="checkbox"
              checked={unread}
              onChange={(event) => setFilter(() => setUnread(event.currentTarget.checked))}
            />
            Unread
          </label>
        </div>
        <div className="filter-row" aria-label="Priority filter">
          {([
            ["", "All priority", undefined],
            ["URGENT", "Urgent", "urgent"],
            ["NORMAL", "Normal", "normal"],
            ["LOW", "Low", "low"],
          ] as const).map(([value, label, dot]) => (
            <button
              className={`filter-chip${(priority ?? "") === value ? " filter-chip-active" : ""}`}
              type="button"
              key={label}
              aria-pressed={(priority ?? "") === value}
              onClick={() => setFilter(() => setPriority(value || undefined))}
            >
              {dot && <span className={`priority-dot priority-${dot}`} />}
              {label}
            </button>
          ))}
          <label className="reply-filter">
            <Filter size={13} />
            <select
              aria-label="Reply status"
              value={replyStatus ?? ""}
              onChange={(event) => setFilter(() => setReplyStatus(
                (event.currentTarget.value || undefined) as InboxQuery["replyStatus"],
              ))}
            >
              <option value="">Any reply status</option>
              <option value="Open">Open</option>
              <option value="Replied">Replied</option>
              <option value="Done">Done</option>
              <option value="Not applicable">Not applicable</option>
            </select>
          </label>
        </div>

        <div className="inbox-results" aria-live="polite">
          {result.kind === "loading" ? (
            <p className="data-state" role="status">Loading messages…</p>
          ) : result.kind === "session_required" ? (
            <div className="data-state" role="alert">
              <p>Your browser session expired. Reconnect Gmail in this browser to view messages.</p>
              <a className="button button-secondary" href={oauthStartUrl}>Connect Gmail</a>
            </div>
          ) : result.kind === "error" ? (
            <div className="data-state" role="alert">
              <p>{result.message}</p>
              <button className="button button-secondary" type="button" onClick={() => setReload((value) => value + 1)}>
                Try again
              </button>
            </div>
          ) : result.data.items.length === 0 ? (
            <p className="data-state" role="status">
              {result.data.total === 0 ? "No messages match these filters." : "No messages on this page."}
            </p>
          ) : (
            <ul className="message-list">
              {result.data.items.map((message) => (
                <li className="message-card" key={message.id}>
                  <div className="message-card-heading">
                    <div className="message-card-main">
                      <strong>{message.subject || "(No subject)"}</strong>
                      <span className="message-sender">{message.sender}</span>
                    </div>
                    <time dateTime={message.receivedAt}>{formatReceivedAt(message.receivedAt)}</time>
                  </div>
                  <div className="message-card-details">
                    <span className={`priority-label priority-label-${(message.urgency || "normal").toLowerCase()}`}>
                      {message.urgency || "Unclassified"}
                    </span>
                    <span>Classification: {message.responseRequirement || "Unclear"}</span>
                    <span>Classified by: {message.classificationSource || "Pending"}</span>
                    <span>Response: {message.responseRequirement || "Unclear"}</span>
                    <span>Reply status: {message.replyStatus}</span>
                    {message.deadlineAt && <span>Deadline: {formatReceivedAt(message.deadlineAt)}</span>}
                    {message.isUnread && <span className="unread-label">Unread</span>}
                  </div>
                </li>
              ))}
            </ul>
          )}
        </div>

        {result.kind === "ready" && result.data.total > 0 && (
          <nav className="inbox-pagination" aria-label="Inbox pages">
            <span>
              Showing {offset + 1}–{Math.min(offset + result.data.items.length, result.data.total)} of {result.data.total.toLocaleString()}
            </span>
            <div>
              <button
                className="button button-quiet"
                type="button"
                disabled={offset === 0}
                onClick={() => setOffset(Math.max(0, offset - PAGE_SIZE))}
              >
                Previous
              </button>
              <span aria-live="polite">Page {currentPage} of {totalPages}</span>
              <button
                className="button button-quiet"
                type="button"
                disabled={!result.data.hasMore}
                onClick={() => setOffset(offset + PAGE_SIZE)}
              >
                Next
              </button>
            </div>
          </nav>
        )}
      </section>
      <div className="inbox-disclaimer">
        <span className="read-only-badge"><span className="mini-lock" /> Gmail is read-only</span>
        <span>Message bodies are not shown in this list.</span>
      </div>
    </>
  );
}
