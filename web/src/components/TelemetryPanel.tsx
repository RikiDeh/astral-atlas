import { useEffect, useState } from "react";
import { formatAge, roundCoord } from "../lib/mapCoords";
import type { ConnectionStatus, TrackState } from "../lib/types";
import { StatusBadge } from "./StatusBadge";

interface TelemetryPanelProps {
  state: TrackState;
  confidence: number;
  position: { x: number; y: number } | null;
  receivedAt: number | null;
  follow: boolean;
  onToggleFollow: () => void;
  connection: ConnectionStatus;
  wsUrl: string;
}

const CONNECTION_LABEL: Record<ConnectionStatus, string> = {
  connecting: "Linking",
  open: "Link active",
  closed: "Link lost",
};

export function TelemetryPanel({
  state,
  confidence,
  position,
  receivedAt,
  follow,
  onToggleFollow,
  connection,
  wsUrl,
}: TelemetryPanelProps) {
  const [now, setNow] = useState(Date.now());

  useEffect(() => {
    const timer = window.setInterval(() => setNow(Date.now()), 500);
    return () => window.clearInterval(timer);
  }, []);

  const age = receivedAt === null ? null : Math.max(0, now - receivedAt);
  const percent = Math.round(Math.min(1, Math.max(0, confidence)) * 100);

  return (
    <section className="telemetry hud-panel" aria-label="Tracker telemetry">
      <div className="telemetry__head">
        <p className="micro-label">Signal</p>
        <span className="telemetry__serial">TRK-05</span>
      </div>

      <StatusBadge state={state} />

      <div className="meter" aria-label={`Confidence ${percent} percent`}>
        <div className="meter__top">
          <span className="micro-label">Confidence</span>
          <span className="meter__value">{percent}%</span>
        </div>
        <div className="meter__track">
          <div className="meter__fill" style={{ width: `${percent}%` }} />
          <span className="meter__threshold" title="Lock threshold 53%" />
        </div>
      </div>

      <dl className="coordinates">
        <div>
          <dt>East</dt>
          <dd>{roundCoord(position?.x)}</dd>
        </div>
        <div>
          <dt>South</dt>
          <dd>{roundCoord(position?.y)}</dd>
        </div>
        <div>
          <dt>Packet</dt>
          <dd>{formatAge(age)}</dd>
        </div>
      </dl>

      <div className="telemetry__row">
        <span className="micro-label">Auto-follow</span>
        <button
          type="button"
          role="switch"
          aria-checked={follow}
          aria-label="Auto-follow character"
          className={`switch ${follow ? "is-on" : ""}`}
          onClick={onToggleFollow}
        >
          <span className="switch__knob" />
        </button>
      </div>

      <footer className="telemetry__footer">
        <span className={`connection connection--${connection}`}>
          <span className="connection__dot" aria-hidden="true" />
          {CONNECTION_LABEL[connection]}
        </span>
        <code title={wsUrl}>{wsUrl.replace(/^wss?:\/\//, "")}</code>
      </footer>
    </section>
  );
}
