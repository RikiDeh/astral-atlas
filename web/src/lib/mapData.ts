import type {
  HudToChart,
  MapManifest,
  MapMarker,
  MapRegion,
  RegionMember,
} from "./types";

export const FALLBACK_MANIFEST: MapManifest = {
  width: 1920,
  height: 1080,
  tileSize: 256,
  minZoom: 0,
  maxZoom: 3,
  tileCount: 0,
};

export interface ManifestLoad {
  manifest: MapManifest;
  available: boolean;
}

export type MarkerSource = string;

export interface MarkersLoad {
  markers: MapMarker[];
  available: boolean;
  source: MarkerSource;
}

function positiveNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) && value > 0
    ? value
    : null;
}

export async function loadManifest(): Promise<ManifestLoad> {
  try {
    const response = await fetch("/tiles/tiles.json", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = (await response.json()) as Record<string, unknown>;
    const width = positiveNumber(data.width);
    const height = positiveNumber(data.height);
    const maxZoom =
      typeof data.max_zoom === "number" && Number.isInteger(data.max_zoom)
        ? data.max_zoom
        : null;
    if (width === null || height === null || maxZoom === null) {
      throw new Error("invalid tiles.json");
    }
    return {
      available: true,
      manifest: {
        width,
        height,
        tileSize:
          typeof data.tile_size === "number" && data.tile_size > 0
            ? data.tile_size
            : 256,
        minZoom: 0,
        maxZoom,
        tileCount:
          typeof data.tile_count === "number" ? data.tile_count : 0,
      },
    };
  } catch {
    return { manifest: FALLBACK_MANIFEST, available: false };
  }
}

function sanitizeMarker(
  value: unknown,
  index: number,
): MapMarker | null {
  if (typeof value !== "object" || value === null) return null;
  const record = value as Record<string, unknown>;
  const x = typeof record.x === "number" ? record.x : Number.NaN;
  const y = typeof record.y === "number" ? record.y : Number.NaN;
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  const name =
    typeof record.name === "string" && record.name.trim()
      ? record.name.trim()
      : `Marker ${index + 1}`;
  const category =
    typeof record.category === "string" && record.category.trim()
      ? record.category.trim()
      : "Uncategorised";
  const rawId = typeof record.id === "string" && record.id.trim()
    ? record.id.trim()
    : `${category}-${x}-${y}-${index}`;
  return {
    id: rawId,
    name,
    category,
    x,
    y,
    description:
      typeof record.description === "string" ? record.description : undefined,
    type: typeof record.type === "string" ? record.type : undefined,
    group: typeof record.group === "string" ? record.group : undefined,
    icon: typeof record.icon === "string" ? record.icon : undefined,
  };
}

async function fetchMarkers(path: string): Promise<MapMarker[] | null> {
  try {
    const response = await fetch(path, { cache: "no-store" });
    if (!response.ok) return null;
    const data = (await response.json()) as unknown;
    const list = Array.isArray(data)
      ? data
      : typeof data === "object" &&
          data !== null &&
          Array.isArray((data as Record<string, unknown>).markers)
        ? ((data as Record<string, unknown>).markers as unknown[])
        : [];
    return list
      .map((item, index) => sanitizeMarker(item, index))
      .filter((item): item is MapMarker => item !== null);
  } catch {
    return null;
  }
}

/**
 * User-provided markers win; the bundled example keeps the UI populated on a
 * fresh checkout. Copy ``markers.example.json`` to ``markers.json`` to edit.
 */
export async function loadMarkers(): Promise<MarkersLoad> {
  const primary = await fetchMarkers("/markers.json");
  if (primary !== null) {
    return { markers: primary, available: true, source: "markers.json" };
  }
  const example = await fetchMarkers("/markers.example.json");
  if (example !== null) {
    return {
      markers: example,
      available: true,
      source: "markers.example.json",
    };
  }
  return { markers: [], available: false, source: "none" };
}

function finiteNumber(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function sanitizeMembers(value: unknown, region: string): RegionMember[] {
  if (Array.isArray(value)) {
    const members: RegionMember[] = [];
    for (const item of value) {
      if (typeof item !== "object" || item === null) continue;
      const record = item as Record<string, unknown>;
      const id = typeof record.region === "string" ? record.region.trim() : "";
      const offsetX = finiteNumber(record.offsetX) ?? 0;
      const offsetY = finiteNumber(record.offsetY) ?? 0;
      if (id) members.push({ region: id, offsetX, offsetY });
    }
    if (members.length > 0) return members;
  }
  return [{ region, offsetX: 0, offsetY: 0 }];
}

function sanitizeAffine(value: unknown): HudToChart | undefined {
  if (typeof value !== "object" || value === null) return undefined;
  const record = value as Record<string, unknown>;
  const matrix = record.A;
  const offset = record.t;
  if (
    !Array.isArray(matrix) ||
    matrix.length !== 2 ||
    !matrix.every(
      (row) => Array.isArray(row) && row.length === 2 && row.every((n) => finiteNumber(n) !== null),
    ) ||
    !Array.isArray(offset) ||
    offset.length !== 2 ||
    !offset.every((n) => finiteNumber(n) !== null)
  ) {
    return undefined;
  }
  return {
    A: [
      [matrix[0][0] as number, matrix[0][1] as number],
      [matrix[1][0] as number, matrix[1][1] as number],
    ],
    t: [offset[0] as number, offset[1] as number],
  };
}

function sanitizeRegion(value: unknown): MapRegion | null {
  if (typeof value !== "object" || value === null) return null;
  const record = value as Record<string, unknown>;
  const region = typeof record.region === "string" ? record.region.trim() : "";
  const width = positiveNumber(record.width);
  const height = positiveNumber(record.height);
  if (!region || width === null || height === null) return null;
  const maxZoom =
    typeof record.maxZoom === "number" && Number.isInteger(record.maxZoom)
      ? record.maxZoom
      : 0;
  const label =
    typeof record.label === "string" && record.label.trim()
      ? record.label.trim()
      : region;
  const group =
    typeof record.group === "string" && record.group.trim()
      ? record.group.trim()
      : "Other maps";
  const kind =
    typeof record.kind === "string" && record.kind.trim()
      ? record.kind.trim()
      : "overworld";
  return {
    region,
    label,
    group,
    kind,
    frame:
      typeof record.frame === "number" && Number.isInteger(record.frame)
        ? record.frame
        : undefined,
    width,
    height,
    maxZoom,
    minZoom: 0,
    tileCount: typeof record.tileCount === "number" ? record.tileCount : 0,
    tilesPath:
      typeof record.tilesPath === "string" && record.tilesPath
        ? record.tilesPath
        : `/tiles/${region}/{z}/{x}/{y}.png`,
    markersPath:
      typeof record.markersPath === "string" && record.markersPath
        ? record.markersPath
        : null,
    markerCount:
      typeof record.markerCount === "number" ? record.markerCount : undefined,
    members: sanitizeMembers(record.members, region),
    hudToChart: sanitizeAffine(record.hudToChart),
  };
}

export interface RegionsLoad {
  regions: MapRegion[];
  available: boolean;
}

export async function loadRegions(): Promise<RegionsLoad> {
  try {
    const response = await fetch("/regions.json", { cache: "no-store" });
    if (!response.ok) throw new Error(`HTTP ${response.status}`);
    const data = (await response.json()) as Record<string, unknown>;
    const list = Array.isArray(data.regions) ? data.regions : [];
    const regions = list
      .map(sanitizeRegion)
      .filter((item): item is MapRegion => item !== null);
    if (regions.length === 0) throw new Error("no regions");
    return { regions, available: true };
  } catch {
    return { regions: [], available: false };
  }
}

export async function loadRegionMarkers(
  path: string | null,
): Promise<MarkersLoad> {
  if (!path) return { markers: [], available: false, source: "none" };
  const markers = await fetchMarkers(path);
  if (markers === null) {
    return { markers: [], available: false, source: "none" };
  }
  return { markers, available: true, source: path };
}
