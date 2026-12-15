import { useEffect, useState } from "react";
import type { ConnectionStatus, MapRegion } from "../lib/types";

interface TopBarProps {
  connection: ConnectionStatus;
  wsUrl: string;
  mapLabel: string;
  regions: MapRegion[];
  activeRegion: string | null;
  onRegion: (id: string) => void;
}

const CONNECTION_COPY: Record<ConnectionStatus, string> = {
  connecting: "Acquiring link",
  open: "Link active",
  closed: "Link severed",
};

function Sigil() {
  return (
    <svg className="brand__sigil" viewBox="0 0 64 64" aria-hidden="true">
      <circle cx="32" cy="32" r="28.5" />
      <circle cx="32" cy="32" r="21" className="sigil-thin" />
      <path d="M32 4.5v9M32 50.5v9M4.5 32h9M50.5 32h9" />
      <path d="M32 16.5 37 29l10.5 3-10.5 3-5 12.5-5-12.5L16.5 35 27 32z" />
      <circle cx="32" cy="32" r="3.4" className="sigil-core" />
    </svg>
  );
}

function clockText(): string {
  return new Date().toLocaleTimeString([], {
    hour: "2-digit",
    minute: "2-digit",
    second: "2-digit",
    hour12: false,
  });
}

export function TopBar({
  connection,
  wsUrl,
  mapLabel,
  regions,
  activeRegion,
  onRegion,
}: TopBarProps) {
  const [clock, setClock] = useState(clockText);

  useEffect(() => {
    const timer = window.setInterval(() => setClock(clockText()), 1000);
    return () => window.clearInterval(timer);
  }, []);

  return (
    <header className="topbar">
      <div className="brand">
        <Sigil />
        <div className="brand__text">
          <p className="brand__kicker">WuWa Field Instrument · No. 04</p>
          <h1 className="brand__title">
            Astral <em>Atlas</em>
          </h1>
        </div>
      </div>

      <div className="topbar__spine" aria-hidden="true">
        <span />
        <span className="topbar__spine-label">Live cartography</span>
        <span />
      </div>

      <div className="topbar__meta">
        {regions.length > 0 ? (
          <label className="topbar__region">
            <span className="sr-only">Region</span>
            <select
              value={activeRegion ?? ""}
              onChange={(event) => onRegion(event.target.value)}
              title="Switch region"
            >
              {regions.map((region) => (
                <option key={region.region} value={region.region}>
                  {region.region}
                </option>
              ))}
            </select>
          </label>
        ) : null}
        <span className="topbar__map" title="Active map image">
          {mapLabel}
        </span>
        <span className={`link-pill link-pill--${connection}`}>
          <span className="link-pill__dot" aria-hidden="true" />
          {CONNECTION_COPY[connection]}
        </span>
        <code className="topbar__url" title={wsUrl}>
          {wsUrl.replace(/^wss?:\/\//, "")}
        </code>
        <time className="topbar__clock" dateTime={new Date().toISOString()}>
          {clock}
        </time>
      </div>
    </header>
  );
}
