import { Check, CircleAlert, LoaderCircle, Minus } from "lucide-react";
import type { ServiceState } from "../api/client";

const labels: Record<ServiceState, string> = {
  checking: "Checking",
  online: "Online",
  offline: "Offline",
  unavailable: "Unavailable",
};

interface StatusIndicatorProps {
  state: ServiceState;
  compact?: boolean;
}

export function StatusIndicator({
  state,
  compact = false,
}: StatusIndicatorProps) {
  const Icon =
    state === "online"
      ? Check
      : state === "checking"
        ? LoaderCircle
        : state === "offline"
          ? CircleAlert
          : Minus;

  return (
    <span className={`status-indicator status-${state}`}>
      <Icon aria-hidden="true" size={compact ? 12 : 14} />
      {!compact && <span>{labels[state]}</span>}
      {compact && <span className="sr-only">{labels[state]}</span>}
    </span>
  );
}
