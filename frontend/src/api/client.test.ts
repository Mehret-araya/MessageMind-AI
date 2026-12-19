import { afterEach, describe, expect, it, vi } from "vitest";
import { fetchDashboardStats, fetchInboxMessages } from "./client";

afterEach(() => vi.unstubAllGlobals());

describe("authenticated API client", () => {
  it("requests dashboard statistics with browser session credentials", async () => {
    const fetchMock = vi.fn().mockResolvedValue({
      status: 200,
      ok: true,
      json: async () => ({
        total_messages: 671,
        unique_threads: 658,
        classified_messages: 671,
        unclassified_messages: 0,
        urgent_messages: 2,
        needs_reply: 3,
        upcoming_deadlines: 1,
        unread_messages: 10,
      }),
    });
    vi.stubGlobal("fetch", fetchMock);

    const result = await fetchDashboardStats();

    expect(result.kind).toBe("ready");
    expect(fetchMock).toHaveBeenCalledWith(
      "/api/dashboard/stats",
      expect.objectContaining({ credentials: "include" }),
    );
  });

  it("encodes inbox filters and pagination and handles unauthorized sessions", async () => {
    const fetchMock = vi.fn()
      .mockResolvedValueOnce({
        status: 200,
        ok: true,
        json: async () => ({
          items: [],
          total: 0,
          limit: 10,
          offset: 20,
          has_more: false,
        }),
      })
      .mockResolvedValueOnce({ status: 401, ok: false });
    vi.stubGlobal("fetch", fetchMock);

    const result = await fetchInboxMessages({
      priority: "URGENT",
      responseRequirement: "Required",
      replyStatus: "Open",
      unread: true,
      q: "sender name",
      limit: 10,
      offset: 20,
    });
    const requestUrl = fetchMock.mock.calls[0][0] as string;
    const params = new URL(requestUrl, "http://localhost").searchParams;

    expect(result.kind).toBe("ready");
    expect(params.get("priority")).toBe("URGENT");
    expect(params.get("response_requirement")).toBe("Required");
    expect(params.get("reply_status")).toBe("Open");
    expect(params.get("unread")).toBe("true");
    expect(params.get("q")).toBe("sender name");
    expect(params.get("limit")).toBe("10");
    expect(params.get("offset")).toBe("20");
    expect(fetchMock.mock.calls[0][1]).toEqual(
      expect.objectContaining({ credentials: "include" }),
    );

    expect(await fetchInboxMessages()).toEqual({ kind: "session_required" });
  });
});
