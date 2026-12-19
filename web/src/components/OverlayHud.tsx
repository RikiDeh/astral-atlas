import { useEffect, useMemo, useState } from "react";
import { stateLabel } from "./StatusBadge";
import { useTrackerSocket } from "../hooks/useTrackerSocket";
import { defaultWsUrl, roundCoord } from "../lib/mapCoords";
import type { ConnectionStatus, TrackState } from "../lib/types";

const WS_STORAGE_KEY = "wuwa.wsUrl";

function resolveOverlayWsUrl(desktopPort: number | null): string {
  if (typeof window === "undefined") return defaultWsUrl();
  const override = new URLSearchParams(window.location.search).get("ws");
  if (override && /^wss?:\/\//.test(override)) return override;
  if (desktopPort !== null) {
    const hostname = window.location.hostname || "127.0.0.1";
    const protocol = window.location.protocol === "https:" ? "wss" : "ws";
    return `${protocol}://${hostname}:${desktopPort}`;
  }
  try {
    const stored = window.localStorage.getItem(WS_STORAGE_KEY);
    if (stored && /^wss?:\/\//.test(stored)) return stored;
  } catch {
    // Storage is optional.
  }
  return defaultWsUrl();
}

function useDesktopPort(): number | null {
  const [port, setPort] = useState<number | null>(null);
  useEffect(() => {
    let cancelled = false;
    void fetch("/app-config.json", { cache: "no-store" })
      .then((response) => (response.ok ? response.json() : null))
      .then((data: unknown) => {
        if (cancelled || typeof data !== "object" || data === null) return;
        const value = (data as Record<string, unknown>).trackerPort;
        if (typeof value === "number" && Number.isFinite(value) && value > 0) {
          setPort(value);
        }
      })
      .catch(() => {
        // Not in the desktop shell.
      });
    return () => {
      cancelled = true;
    };
  }, []);
  return port;
}

const CONNECTION_COPY: Record<ConnectionStatus, string> = {
  connecting: "Linking",
  open: "Live",
  closed: "No link",
};

/**
 * Compact always-on-top HUD rendered when the desktop shell opens the overlay
 * window with ``?overlay=1``. Read-only: it mirrors the tracker socket and
 * stays tiny so it repaints cheaply over the game.
 */
export function OverlayHud() {
  const desktopPort = useDesktopPort();
  const wsUrl = useMemo(() => resolveOverlayWsUrl(desktopPort), [desktopPort]);
  const { payload, status } = useTrackerSocket(wsUrl);
  const state: TrackState =
    status === "open" ? payload?.state ?? "SEARCHING" : "DISCONNECTED";
  const confidence = payload?.confidence ?? 0;
  const percent = Math.round(Math.min(1, Math.max(0, confidence)) * 100);
  const world = payload?.world ?? null;
  const modifier = state.toLowerCase().replaceAll("_", "-");

  return (
    <div className={`overlay-hud overlay-hud--${modifier}`}>
      <div className="overlay-hud__row">
        <span className={`overlay-hud__dot overlay-hud__dot--${modifier}`} aria-hidden="true" />
        <span className="overlay-hud__state">{stateLabel(state)}</span>
        <span className="overlay-hud__link">{CONNECTION_COPY[status]}</span>
      </div>
      <div className="overlay-hud__coords">
        <span>
          <em>X</em>
          {roundCoord(world?.x)}
        </span>
        <span>
          <em>Y</em>
          {roundCoord(world?.y)}
        </span>
      </div>
      <div className="overlay-hud__meter" aria-label={`Confidence ${percent} percent`}>
        <span style={{ width: `${percent}%` }} />
      </div>
    </div>
  );
}
