export type TrackState =
  | "LOCKED"
  | "SEARCHING"
  | "PAUSED"
  | "LOST_LOCK"
  | "DISCONNECTED";

export interface TrackerPayload {
  x: number | null;
  y: number | null;
  confidence: number;
  state: TrackState;
  timestamp: number;
  region?: string | null;
}

export interface TrackerSnapshot extends TrackerPayload {
  receivedAt: number;
}

export type ConnectionStatus = "connecting" | "open" | "closed";

export const TRACK_STATES: readonly TrackState[] = [
  "LOCKED",
  "SEARCHING",
  "PAUSED",
  "LOST_LOCK",
  "DISCONNECTED",
] as const;

export interface MapMarker {
  id: string;
  name: string;
  category: string;
  x: number;
  y: number;
  description?: string;
}

export interface MapManifest {
  width: number;
  height: number;
  tileSize: number;
  minZoom: number;
  maxZoom: number;
  tileCount: number;
}

/** A region available for display, listed in /regions.json. */
export interface MapRegion {
  region: string;
  width: number;
  height: number;
  maxZoom: number;
  minZoom: number;
  tileCount: number;
  tilesPath: string;
  markersPath: string | null;
  markerCount?: number;
}
