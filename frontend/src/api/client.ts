export type ServiceState = "checking" | "online" | "offline" | "unavailable";

export interface SystemHealth {
  backend: ServiceState;
  database: ServiceState;
  checkedAt: Date | null;
}

export interface GoogleSyncStatus {
  status: string;
  initialBackfillCompleted: boolean;
  lastSuccessfulSyncAt: string | null;
  lastReconciliationAt: string | null;
  lastError: string | null;
}

export type GoogleSyncStatusResult =
  | { kind: "ready"; data: GoogleSyncStatus }
  | { kind: "session_required" }
  | { kind: "error"; message: string };

export interface DashboardStats {
  totalMessages: number;
  uniqueThreads: number;
  classifiedMessages: number;
  unclassifiedMessages: number;
  urgentMessages: number;
  needsReply: number;
  upcomingDeadlines: number;
  unreadMessages: number;
}

export interface InboxMessage {
  id: string;
  sender: string;
  subject: string | null;
  receivedAt: string;
  isUnread: boolean;
  classificationSource: string | null;
  classificationConfidence: number | null;
  responseRequirement: string | null;
  deadlineType: string | null;
  deadlineAt: string | null;
  urgency: "URGENT" | "NORMAL" | "LOW" | null;
  replyStatus: "Open" | "Replied" | "Done" | "Not applicable";
}

export interface InboxQuery {
  priority?: "URGENT" | "NORMAL" | "LOW";
  responseRequirement?: "Required" | "Not required" | "Unclear";
  replyStatus?: "Open" | "Replied" | "Done" | "Not applicable";
  unread?: boolean;
  q?: string;
  limit?: number;
  offset?: number;
}

export interface InboxPage {
  items: InboxMessage[];
  total: number;
  limit: number;
  offset: number;
  hasMore: boolean;
}

export type ApiDataResult<T> =
  | { kind: "ready"; data: T }
  | { kind: "session_required" }
  | { kind: "error"; message: string };

interface HealthResponse {
  status?: unknown;
}

interface SyncStatusResponse {
  status?: unknown;
  initial_backfill_completed?: unknown;
  last_successful_sync_at?: unknown;
  last_reconciliation_at?: unknown;
  last_error?: unknown;
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === "number" && Number.isInteger(value) && value >= 0;
}

function nullableNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function nullableStringValue(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

function isDashboardStats(value: unknown): value is Record<string, unknown> {
  if (typeof value !== "object" || value === null) return false;
  const stats = value as Record<string, unknown>;
  return [
    "total_messages",
    "unique_threads",
    "classified_messages",
    "unclassified_messages",
    "urgent_messages",
    "needs_reply",
    "upcoming_deadlines",
    "unread_messages",
  ].every((key) => isNonNegativeInteger(stats[key]));
}

function parseInboxMessage(value: unknown): InboxMessage | null {
  if (typeof value !== "object" || value === null) return null;
  const message = value as Record<string, unknown>;
  const validUrgency =
    message.urgency === null ||
    message.urgency === "URGENT" ||
    message.urgency === "NORMAL" ||
    message.urgency === "LOW";
  const validReplyStatus = ["Open", "Replied", "Done", "Not applicable"].includes(
    String(message.reply_status),
  );
  if (
    typeof message.id !== "string" ||
    typeof message.sender !== "string" ||
    (message.subject !== null && typeof message.subject !== "string") ||
    typeof message.received_at !== "string" ||
    typeof message.is_unread !== "boolean" ||
    !validUrgency ||
    !validReplyStatus
  ) {
    return null;
  }
  return {
    id: message.id,
    sender: message.sender,
    subject: message.subject,
    receivedAt: message.received_at,
    isUnread: message.is_unread,
    classificationSource: nullableStringValue(message.classification_source),
    classificationConfidence: nullableNumber(message.classification_confidence),
    responseRequirement: nullableStringValue(message.response_requirement),
    deadlineType: nullableStringValue(message.deadline_type),
    deadlineAt: nullableStringValue(message.deadline_at),
    urgency: message.urgency as InboxMessage["urgency"],
    replyStatus: message.reply_status as InboxMessage["replyStatus"],
  };
}

const apiBaseUrl = (import.meta.env.VITE_API_BASE_URL || "/api").replace(
  /\/+$/,
  "",
);

export const oauthStartUrl =
  import.meta.env.VITE_OAUTH_START_URL ||
  `${apiBaseUrl}/oauth/google/start`;

function nullableString(value: unknown): string | null {
  return typeof value === "string" ? value : null;
}

export async function fetchGoogleSyncStatus(
  signal?: AbortSignal,
): Promise<GoogleSyncStatusResult> {
  let response: Response;
  try {
    response = await fetch(`${apiBaseUrl}/sync/google/status`, {
      headers: { Accept: "application/json" },
      credentials: "include",
      signal,
    });
  } catch {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    return { kind: "error", message: "Unable to contact the backend." };
  }

  if (response.status === 401) return { kind: "session_required" };
  if (!response.ok) {
    return { kind: "error", message: "Unable to load Gmail sync status." };
  }

  let body: SyncStatusResponse;
  try {
    body = await response.json();
  } catch {
    return { kind: "error", message: "The backend returned an invalid response." };
  }
  if (
    typeof body.status !== "string" ||
    typeof body.initial_backfill_completed !== "boolean"
  ) {
    return { kind: "error", message: "The backend returned an invalid response." };
  }

  return {
    kind: "ready",
    data: {
      status: body.status,
      initialBackfillCompleted: body.initial_backfill_completed,
      lastSuccessfulSyncAt: nullableString(body.last_successful_sync_at),
      lastReconciliationAt: nullableString(body.last_reconciliation_at),
      lastError:
        typeof body.last_error === "string" &&
        /^[a-z0-9_]{1,80}$/.test(body.last_error)
          ? body.last_error
          : null,
    },
  };
}

export async function fetchDashboardStats(
  signal?: AbortSignal,
): Promise<ApiDataResult<DashboardStats>> {
  let response: Response;
  try {
    response = await fetch(`${apiBaseUrl}/dashboard/stats`, {
      headers: { Accept: "application/json" },
      credentials: "include",
      signal,
    });
  } catch {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    return { kind: "error", message: "Unable to contact the backend." };
  }
  if (response.status === 401) return { kind: "session_required" };
  if (!response.ok) {
    return { kind: "error", message: "Unable to load dashboard statistics." };
  }
  try {
    const body: unknown = await response.json();
    if (!isDashboardStats(body)) {
      return { kind: "error", message: "The backend returned invalid statistics." };
    }
    return {
      kind: "ready",
      data: {
        totalMessages: body.total_messages as number,
        uniqueThreads: body.unique_threads as number,
        classifiedMessages: body.classified_messages as number,
        unclassifiedMessages: body.unclassified_messages as number,
        urgentMessages: body.urgent_messages as number,
        needsReply: body.needs_reply as number,
        upcomingDeadlines: body.upcoming_deadlines as number,
        unreadMessages: body.unread_messages as number,
      },
    };
  } catch {
    return { kind: "error", message: "The backend returned an invalid response." };
  }
}

export async function fetchInboxMessages(
  query: InboxQuery = {},
  signal?: AbortSignal,
): Promise<ApiDataResult<InboxPage>> {
  const params = new URLSearchParams();
  if (query.priority) params.set("priority", query.priority);
  if (query.responseRequirement) {
    params.set("response_requirement", query.responseRequirement);
  }
  if (query.replyStatus) params.set("reply_status", query.replyStatus);
  if (query.unread !== undefined) params.set("unread", String(query.unread));
  if (query.q?.trim()) params.set("q", query.q.trim());
  params.set("limit", String(query.limit ?? 25));
  params.set("offset", String(query.offset ?? 0));

  let response: Response;
  try {
    response = await fetch(`${apiBaseUrl}/messages?${params.toString()}`, {
      headers: { Accept: "application/json" },
      credentials: "include",
      signal,
    });
  } catch {
    if (signal?.aborted) throw new DOMException("Aborted", "AbortError");
    return { kind: "error", message: "Unable to contact the backend." };
  }
  if (response.status === 401) return { kind: "session_required" };
  if (!response.ok) {
    return { kind: "error", message: "Unable to load inbox messages." };
  }
  try {
    const body: unknown = await response.json();
    if (typeof body !== "object" || body === null) throw new Error();
    const page = body as Record<string, unknown>;
    if (
      !Array.isArray(page.items) ||
      !page.items.every((item) => parseInboxMessage(item) !== null) ||
      !isNonNegativeInteger(page.total) ||
      !isNonNegativeInteger(page.limit) ||
      !isNonNegativeInteger(page.offset) ||
      typeof page.has_more !== "boolean"
    ) {
      throw new Error();
    }
    return {
      kind: "ready",
      data: {
        items: page.items.map((item) => parseInboxMessage(item)!),
        total: page.total,
        limit: page.limit,
        offset: page.offset,
        hasMore: page.has_more,
      },
    };
  } catch {
    return { kind: "error", message: "The backend returned an invalid inbox response." };
  }
}

export async function requestGoogleSync(): Promise<
  "queued" | "already_queued"
> {
  let response: Response;
  try {
    response = await fetch(`${apiBaseUrl}/sync/google`, {
      method: "POST",
      headers: { Accept: "application/json" },
      credentials: "include",
    });
  } catch {
    throw new Error("Unable to contact the backend.");
  }
  if (!response.ok) {
    if (response.status === 401) {
      throw new Error("Connect Gmail in this browser before syncing.");
    }
    if (response.status === 404) {
      throw new Error("Gmail is not connected to this application.");
    }
    throw new Error("Unable to queue Gmail synchronization.");
  }

  try {
    const body: { status?: unknown } = await response.json();
    if (body.status === "queued" || body.status === "already_queued") {
      return body.status;
    }
  } catch {
    // The response body is validated below and reported as a generic API error.
  }
  throw new Error("The backend returned an invalid sync response.");
}

async function checkEndpoint(path: string, signal: AbortSignal) {
  const response = await fetch(`${apiBaseUrl}${path}`, {
    headers: { Accept: "application/json" },
    credentials: "include",
    signal,
  });
  if (!response.ok) return false;

  const body: HealthResponse = await response.json();
  return body.status === "healthy";
}

export async function fetchSystemHealth(
  signal: AbortSignal,
): Promise<SystemHealth> {
  const [backend, database] = await Promise.all([
    checkEndpoint("/health", signal).catch(() => null),
    checkEndpoint("/health/database", signal).catch(() => null),
  ]);

  return {
    backend:
      backend === null ? "offline" : backend ? "online" : "unavailable",
    database:
      database === null
        ? backend === null
          ? "unavailable"
          : "offline"
        : database
          ? "online"
          : "unavailable",
    checkedAt: new Date(),
  };
}

export function initialSystemHealth(): SystemHealth {
  return {
    backend: "checking",
    database: "checking",
    checkedAt: null,
  };
}
