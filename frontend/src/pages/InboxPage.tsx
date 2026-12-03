import { Filter, Search, SlidersHorizontal } from "lucide-react";
import { SectionHeading } from "../components/SectionHeading";
import { UnavailablePanel } from "../components/UnavailablePanel";

export function InboxPage() {
  return (
    <>
      <SectionHeading
        eyebrow="YOUR MESSAGES"
        title="Inbox"
        description="A focused view of messages that need your attention."
      />
      <section className="surface inbox-workspace">
        <div className="inbox-toolbar">
          <label className="search-field">
            <Search size={16} />
            <input
              type="search"
              placeholder="Search your inbox"
              aria-label="Search your inbox"
              disabled
            />
            <span className="keyboard-hint">⌘ K</span>
          </label>
          <button className="button button-quiet" type="button" disabled>
            <SlidersHorizontal size={15} /> Filters
          </button>
        </div>
        <div className="filter-row" aria-label="Priority filter">
          {["All priority", "Urgent", "Normal", "Low"].map((filter, index) => (
            <button
              className={`filter-chip${index === 0 ? " filter-chip-active" : ""}`}
              type="button"
              key={filter}
              disabled
              title="Message API is not available yet"
            >
              {index > 0 && <span className={`priority-dot priority-${filter.toLowerCase()}`} />}
              {filter}
            </button>
          ))}
          <span className="filter-unavailable"><Filter size={13} /> Filters activate when messages are available</span>
        </div>
        <div className="inbox-empty">
          <UnavailablePanel
            title="Your messages will show up here"
            description="The backend doesn't yet expose an inbox-list endpoint. Connect status and real message data will appear when Gmail synchronization and the read-only message API are implemented."
          />
        </div>
      </section>
      <div className="inbox-disclaimer">
        <span className="read-only-badge"><span className="mini-lock" /> Gmail is read-only</span>
        <span>MessageMind will never send, archive, label, or mark messages as read.</span>
      </div>
    </>
  );
}
