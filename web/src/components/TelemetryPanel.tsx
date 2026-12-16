import { useEffect, useState } from "react";
import { formatAge, roundCoord } from "../lib/mapCoords";
import type { TrackerControl as TrackerControlState } from "../hooks/useTrackerControl";
import type {
  ConnectionStatus,
  TrackState,
  TrackerWorld,
} from "../lib/types";
import { StatusBadge } from "./StatusBadge";
import { TrackerControl } from "./TrackerControl";

interface TelemetryPanelProps {
  state: TrackState;
  confidence: number;
  position: { x: number; y: number } | null;
  world: TrackerWorld | null;
  sceneLabel: string | null;
  receivedAt: number | null;
  follow: boolean;
  onToggleFollow: () => void;
  connection: ConnectionStatus;
  wsUrl: string;
  trackerControl: TrackerControlState;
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
  world,
  sceneLabel,
  receivedAt,
  follow,
  onToggleFollow,
  connection,
  wsUrl,
  trackerControl,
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

      <dl className="coordinates" title="In-game HUD coordinate">
        <div>
          <dt>East</dt>
          <dd>{roundCoord(world?.x ?? position?.x)}</dd>
        </div>
        <div>
          <dt>South</dt>
          <dd>{roundCoord(world?.y ?? position?.y)}</dd>
        </div>
        <div>
          <dt>Packet</dt>
          <dd>{formatAge(age)}</dd>
        </div>
      </dl>

      {sceneLabel ? (
        <p
          className="scene-line"
          title="Layered scene detected from the HUD minimap"
        >
          <span className="scene-line__dot" aria-hidden="true" />
          <span className="micro-label">Layer</span>
          <strong>{sceneLabel}</strong>
        </p>
      ) : null}

      <button
        type="button"
        role="switch"
        aria-checked={follow}
        aria-label="Follow player on the map"
        className={`follow-toggle ${follow ? "is-on" : ""}`}
        onClick={onToggleFollow}
      >
        <span className="follow-toggle__icon" aria-hidden="true">
          <svg viewBox="0 0 24 24">
            <circle cx="12" cy="12" r="5.5" />
            <path d="M12 2.5v4M12 17.5v4M2.5 12h4M17.5 12h4" />
            <circle cx="12" cy="12" r="1.6" className="is-core" />
          </svg>
        </span>
        <span className="follow-toggle__text">
          <span className="follow-toggle__label">Follow player</span>
          <span className="follow-toggle__hint">
            {follow ? "Camera tracks every fix" : "Camera stays where you pan"}
          </span>
        </span>
        <span className={`switch ${follow ? "is-on" : ""}`} aria-hidden="true">
          <span className="switch__knob" />
        </span>
      </button>

      <TrackerControl control={trackerControl} />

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
