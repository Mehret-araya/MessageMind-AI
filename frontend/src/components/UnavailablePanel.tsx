import { Inbox, LockKeyhole, Sparkles } from "lucide-react";

interface UnavailablePanelProps {
  title: string;
  description: string;
  compact?: boolean;
}

export function UnavailablePanel({
  title,
  description,
  compact = false,
}: UnavailablePanelProps) {
  return (
    <div className={`unavailable-panel${compact ? " unavailable-compact" : ""}`}>
      <div className="unavailable-art" aria-hidden="true">
        <div className="unavailable-orbit orbit-one" />
        <div className="unavailable-orbit orbit-two" />
        <div className="unavailable-art-center">
          <Inbox size={compact ? 22 : 27} strokeWidth={1.5} />
          <span className="art-lock"><LockKeyhole size={11} /></span>
        </div>
        {!compact && <Sparkles className="art-sparkle" size={15} />}
      </div>
      <div className="unavailable-copy">
        <h3>{title}</h3>
        <p>{description}</p>
      </div>
    </div>
  );
}
