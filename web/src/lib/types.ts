export type TrackState =
  | "LOCKED"
  | "SEARCHING"
  | "PAUSED"
  | "LOST_LOCK"
  | "DISCONNECTED";

export interface TrackerMatch {
  region: string;
  x: number;
  y: number;
}

/** Raw X/Y/Z readout from the in-game HUD (world units, not map pixels). */
export interface TrackerWorld {
  x: number;
  y: number;
  z: number;
}

export interface TrackerPayload {
  /** Map pixel on the resolved region image. */
  x: number | null;
  /** Map pixel on the resolved region image. */
  y: number | null;
  /** The numbers the player sees in the HUD, kept for display. */
  world?: TrackerWorld | null;
  confidence: number;
  state: TrackState;
  timestamp: number;
  region?: string | null;
  /** Every region whose bounds contain the coordinate (sub-maps overlap the overworld). */
  matches?: TrackerMatch[];
  /** Layered scene detected from the HUD minimap, when coordinates are ambiguous. */
  scene?: TrackerScene | null;
}

/** Scene identified from the minimap; ``scores`` are palette distances. */
export interface TrackerScene {
  region: string;
  margin: number;
  scores?: Record<string, number>;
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
  /** Kuro marker type id (e.g. ``320000510``). */
  type?: string;
  /** Filter group from the catalog (Enemies, Chests, Gatherables ...). */
  group?: string;
  /** Icon path served from /icons/ when available. */
  icon?: string;
}

export interface MapManifest {
  width: number;
  height: number;
  tileSize: number;
  minZoom: number;
  maxZoom: number;
  tileCount: number;
}

/** Source region folded into a display map, with its pixel offset on that canvas. */
export interface RegionMember {
  region: string;
  offsetX: number;
  offsetY: number;
}

/** Affine HUD world (x, y) -> chart pixel transform, ``A * hud + t``. */
export interface HudToChart {
  A: [[number, number], [number, number]];
  t: [number, number];
}

/** A map available for display, listed in /regions.json. */
export interface MapRegion {
  region: string;
  label: string;
  group: string;
  kind: string;
  frame?: number;
  width: number;
  height: number;
  maxZoom: number;
  minZoom: number;
  tileCount: number;
  tilesPath: string;
  markersPath: string | null;
  markerCount?: number;
  members: RegionMember[];
  hudToChart?: HudToChart;
}

/** Local dev-server control API state for the Python tracker process. */
export type TrackerPhase =
  | "stopped"
  | "starting"
  | "waiting-window"
  | "running"
  | "stopping"
  | "error";

export interface TrackerControlStatus {
  control: boolean;
  available: boolean;
  running: boolean;
  owned: boolean;
  external: boolean;
  phase: TrackerPhase;
  detail: string;
  pid: number | null;
  startedAt: number | null;
  lastExit: { code: number | null; signal: string | null; at: number } | null;
  logTail: string[];
}
