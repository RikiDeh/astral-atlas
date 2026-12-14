import type { TrackState } from "../lib/types";

const LABELS: Record<TrackState, string> = {
  LOCKED: "Locked",
  SEARCHING: "Searching",
  PAUSED: "Paused",
  LOST_LOCK: "Re-locking",
  DISCONNECTED: "Link lost",
};

const DESCRIPTIONS: Record<TrackState, string> = {
  LOCKED: "Position fix stable",
  SEARCHING: "Scanning world map",
  PAUSED: "Holding last fix",
  LOST_LOCK: "Running global search",
  DISCONNECTED: "Waiting for tracker",
};

export function StatusBadge({ state }: { state: TrackState }) {
  const modifier = state.toLowerCase().replaceAll("_", "-");
  return (
    <div className={`status status--${modifier}`}>
      <span className="status__dot" aria-hidden="true" />
      <span className="status__label">{LABELS[state]}</span>
      <span className="status__detail">{DESCRIPTIONS[state]}</span>
    </div>
  );
}

export function stateLabel(state: TrackState): string {
  return LABELS[state];
}
