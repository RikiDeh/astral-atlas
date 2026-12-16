import { useEffect, useState } from "react";
import type {
  ConnectionStatus,
  TrackState,
  TrackerMatch,
  TrackerPayload,
  TrackerScene,
  TrackerSnapshot,
  TrackerWorld,
} from "../lib/types";
import { TRACK_STATES } from "../lib/types";

function isTrackState(value: unknown): value is TrackState {
  return (
    typeof value === "string" &&
    (TRACK_STATES as readonly string[]).includes(value)
  );
}

function parsePayload(raw: string): TrackerPayload | null {
  try {
    const data = JSON.parse(raw) as Record<string, unknown>;
    const x =
      data.x === null ? null : typeof data.x === "number" ? data.x : Number.NaN;
    const y =
      data.y === null ? null : typeof data.y === "number" ? data.y : Number.NaN;
    if (x !== null && !Number.isFinite(x)) return null;
    if (y !== null && !Number.isFinite(y)) return null;
    if (typeof data.confidence !== "number") return null;
    if (!isTrackState(data.state)) return null;
    if (typeof data.timestamp !== "number") return null;
    const matches: TrackerMatch[] = [];
    if (Array.isArray(data.matches)) {
      for (const item of data.matches) {
        if (typeof item !== "object" || item === null) continue;
        const record = item as Record<string, unknown>;
        const region = typeof record.region === "string" ? record.region.trim() : "";
        const mx = record.x;
        const my = record.y;
        if (
          region &&
          typeof mx === "number" &&
          Number.isFinite(mx) &&
          typeof my === "number" &&
          Number.isFinite(my)
        ) {
          matches.push({ region, x: mx, y: my });
        }
      }
    }
    let world: TrackerWorld | null = null;
    if (typeof data.world === "object" && data.world !== null) {
      const record = data.world as Record<string, unknown>;
      if (
        typeof record.x === "number" &&
        Number.isFinite(record.x) &&
        typeof record.y === "number" &&
        Number.isFinite(record.y) &&
        typeof record.z === "number" &&
        Number.isFinite(record.z)
      ) {
        world = { x: record.x, y: record.y, z: record.z };
      }
    }
    let scene: TrackerScene | null = null;
    if (typeof data.scene === "object" && data.scene !== null) {
      const record = data.scene as Record<string, unknown>;
      const region =
        typeof record.region === "string" ? record.region.trim() : "";
      if (region) {
        const scores: Record<string, number> = {};
        if (typeof record.scores === "object" && record.scores !== null) {
          for (const [key, value] of Object.entries(
            record.scores as Record<string, unknown>,
          )) {
            if (typeof value === "number" && Number.isFinite(value)) {
              scores[key] = value;
            }
          }
        }
        scene = {
          region,
          margin:
            typeof record.margin === "number" && Number.isFinite(record.margin)
              ? record.margin
              : 0,
          scores,
        };
      }
    }
    return {
      x,
      y,
      world,
      confidence: data.confidence,
      state: data.state,
      timestamp: data.timestamp,
      region:
        typeof data.region === "string" && data.region.trim()
          ? data.region.trim()
          : null,
      matches,
      scene,
    };
  } catch {
    return null;
  }
}

export interface TrackerSocket {
  payload: TrackerSnapshot | null;
  status: ConnectionStatus;
  url: string;
}

/** Connect to the local tracker bridge, reconnecting with backoff. */
export function useTrackerSocket(url: string): TrackerSocket {
  const [payload, setPayload] = useState<TrackerSnapshot | null>(null);
  const [status, setStatus] = useState<ConnectionStatus>("connecting");

  useEffect(() => {
    let disposed = false;
    let socket: WebSocket | null = null;
    let retry = 0;
    let timer: number | undefined;

    const connect = (): void => {
      if (disposed) return;
      setStatus("connecting");
      try {
        socket = new WebSocket(url);
      } catch {
        setStatus("closed");
        timer = window.setTimeout(connect, 1500);
        return;
      }

      socket.onopen = () => {
        retry = 0;
        setStatus("open");
      };

      socket.onmessage = (event: MessageEvent<string>) => {
        if (typeof event.data !== "string") return;
        const parsed = parsePayload(event.data);
        if (parsed !== null) {
          setPayload({ ...parsed, receivedAt: Date.now() });
        }
      };

      socket.onclose = () => {
        if (disposed) return;
        setStatus("closed");
        const delay = Math.min(10_000, 1000 * 2 ** retry);
        retry += 1;
        timer = window.setTimeout(connect, delay);
      };

      socket.onerror = () => {
        socket?.close();
      };
    };

    connect();
    return () => {
      disposed = true;
      window.clearTimeout(timer);
      socket?.close();
    };
  }, [url]);

  return { payload, status, url };
}
