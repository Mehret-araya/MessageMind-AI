export type ServiceState = "checking" | "online" | "offline" | "unavailable";

export interface SystemHealth {
  backend: ServiceState;
  database: ServiceState;
  checkedAt: Date | null;
}

interface HealthResponse {
  status?: unknown;
}

const apiBaseUrl = (import.meta.env.VITE_API_BASE_URL || "/api").replace(
  /\/+$/,
  "",
);

export const oauthStartUrl =
  import.meta.env.VITE_OAUTH_START_URL ||
  "http://127.0.0.1:8000/oauth/google/start";

async function checkEndpoint(path: string, signal: AbortSignal) {
  const response = await fetch(`${apiBaseUrl}${path}`, {
    headers: { Accept: "application/json" },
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
