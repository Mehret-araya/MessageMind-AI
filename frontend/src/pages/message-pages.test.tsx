import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router-dom";
import {
  fetchDashboardStats,
  fetchInboxMessages,
  type DashboardStats,
  type InboxMessage,
  type InboxPage as InboxPageData,
  type SystemHealth,
} from "../api/client";
import { DashboardPage } from "./DashboardPage";
import { InboxPage } from "./InboxPage";

vi.mock("../api/client", () => ({
  fetchDashboardStats: vi.fn(),
  fetchInboxMessages: vi.fn(),
  oauthStartUrl: "/api/oauth/google/start",
}));

const health: SystemHealth = {
  backend: "online",
  database: "online",
  checkedAt: new Date("2026-01-01T12:00:00Z"),
};

const stats: DashboardStats = {
  totalMessages: 671,
  uniqueThreads: 658,
  classifiedMessages: 671,
  unclassifiedMessages: 0,
  urgentMessages: 12,
  needsReply: 8,
  upcomingDeadlines: 3,
  unreadMessages: 40,
};

const message: InboxMessage = {
  id: "synthetic-message-id",
  sender: "sender@example.test",
  subject: "Synthetic subject",
  receivedAt: "2026-01-02T03:04:05Z",
  isUnread: true,
  classificationSource: "rules",
  classificationConfidence: 0.9,
  responseRequirement: "Required",
  deadlineType: "Explicit",
  deadlineAt: "2026-01-03T03:04:05Z",
  urgency: "URGENT",
  replyStatus: "Open",
};

function inboxPage(overrides: Partial<InboxPageData> = {}): InboxPageData {
  return {
    items: [message],
    total: 1,
    limit: 25,
    offset: 0,
    hasMore: false,
    ...overrides,
  };
}

function renderDashboard() {
  return render(
    <MemoryRouter>
      <DashboardPage health={health} onRefresh={vi.fn()} refreshing={false} />
    </MemoryRouter>,
  );
}

function renderInbox() {
  return render(
    <MemoryRouter>
      <InboxPage />
    </MemoryRouter>,
  );
}

describe("Dashboard and Inbox API integration", () => {
  beforeEach(() => {
    vi.mocked(fetchDashboardStats).mockReset();
    vi.mocked(fetchInboxMessages).mockReset();
    vi.mocked(fetchDashboardStats).mockResolvedValue({ kind: "ready", data: stats });
    vi.mocked(fetchInboxMessages).mockResolvedValue({
      kind: "ready",
      data: inboxPage(),
    });
  });

  afterEach(() => cleanup());

  it("shows dashboard loading state and then real statistics", async () => {
    let resolveStats!: (value: { kind: "ready"; data: DashboardStats }) => void;
    vi.mocked(fetchDashboardStats).mockReturnValue(new Promise((resolve) => {
      resolveStats = resolve;
    }));

    renderDashboard();
    expect(screen.getByText("Loading inbox statistics…")).toBeInTheDocument();

    resolveStats({ kind: "ready", data: stats });
    expect((await screen.findAllByText("671", { selector: ".metric-value" })).length).toBe(2);
    expect(screen.getByText("658 conversations")).toBeInTheDocument();
    expect(fetchDashboardStats).toHaveBeenCalledWith(expect.any(AbortSignal));
  });

  it("handles expired dashboard sessions without exposing API details", async () => {
    vi.mocked(fetchDashboardStats).mockResolvedValue({ kind: "session_required" });

    renderDashboard();

    expect(await screen.findByText(/browser session expired/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Connect in this browser" })).toBeInTheDocument();
  });

  it("renders inbox metadata, filters, and paginates", async () => {
    vi.mocked(fetchInboxMessages)
      .mockResolvedValueOnce({ kind: "ready", data: inboxPage({ total: 51, hasMore: true }) })
      .mockResolvedValueOnce({ kind: "ready", data: inboxPage({ total: 51, offset: 25, hasMore: false }) })
      .mockResolvedValue({ kind: "ready", data: inboxPage({ total: 51, hasMore: true }) });

    renderInbox();

    expect(await screen.findByText("Synthetic subject")).toBeInTheDocument();
    expect(screen.getByText("sender@example.test")).toBeInTheDocument();
    expect(screen.getByText("Classification: Required")).toBeInTheDocument();
    expect(screen.getByText("Classified by: rules")).toBeInTheDocument();
    expect(screen.getByText("Reply status: Open")).toBeInTheDocument();
    expect(screen.getByText("URGENT")).toBeInTheDocument();
    expect(screen.queryByText(/email body/i)).not.toBeInTheDocument();

    fireEvent.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() => expect(fetchInboxMessages).toHaveBeenLastCalledWith(
      expect.objectContaining({ offset: 25 }),
      expect.any(AbortSignal),
    ));

    fireEvent.click(screen.getByRole("button", { name: "Urgent" }));
    await waitFor(() => expect(fetchInboxMessages).toHaveBeenLastCalledWith(
      expect.objectContaining({ priority: "URGENT", limit: 25, offset: 0 }),
      expect.any(AbortSignal),
    ));

    fireEvent.change(screen.getByRole("combobox", { name: "Response requirement" }), {
      target: { value: "Required" },
    });
    fireEvent.click(screen.getByRole("checkbox", { name: "Unread" }));
    await waitFor(() => expect(fetchInboxMessages).toHaveBeenLastCalledWith(
      expect.objectContaining({
        priority: "URGENT",
        responseRequirement: "Required",
        unread: true,
        offset: 0,
      }),
      expect.any(AbortSignal),
    ));

    fireEvent.change(screen.getByRole("searchbox", { name: "Search your inbox" }), {
      target: { value: "sender" },
    });
    await waitFor(() => expect(fetchInboxMessages).toHaveBeenLastCalledWith(
      expect.objectContaining({ q: "sender" }),
      expect.any(AbortSignal),
    ), { timeout: 1500 });

  });

  it("shows empty and safe error states in the inbox", async () => {
    vi.mocked(fetchInboxMessages)
      .mockResolvedValueOnce({ kind: "ready", data: inboxPage({ items: [], total: 0 }) })
      .mockResolvedValueOnce({ kind: "error", message: "Unable to load inbox messages." });

    const view = renderInbox();
    expect(await screen.findByText("No messages match these filters.")).toBeInTheDocument();

    view.unmount();
    renderInbox();
    expect(await screen.findByText("Unable to load inbox messages.")).toBeInTheDocument();
    expect(screen.getByRole("button", { name: "Try again" })).toBeInTheDocument();
  });

  it("asks the user to reconnect when the inbox session is unauthorized", async () => {
    vi.mocked(fetchInboxMessages).mockResolvedValue({ kind: "session_required" });

    renderInbox();

    expect(await screen.findByText(/browser session expired/i)).toBeInTheDocument();
    expect(screen.getByRole("link", { name: "Connect Gmail" })).toBeInTheDocument();
  });
});
