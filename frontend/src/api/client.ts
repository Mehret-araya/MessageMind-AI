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
