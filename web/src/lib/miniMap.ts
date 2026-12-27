import type L from "leaflet";
import type { MapMarker } from "./types";

/** Chart pixels around the player that the mini-map keeps in view. */
export const MINI_VIEW_PIXELS = 2400;
/** Cap on nearby markers drawn at once (each marker is one canvas path). */
export const MAX_NEARBY_MARKERS = 160;

const CATEGORY_PRIORITY: Record<string, number> = {
  Waypoint: 0,
  Featured: 0,
  Chest: 1,
  Battle: 1,
  Echo: 2,
  "Ascension Material": 2,
  Puzzle: 3,
  Mineral: 3,
  Quest: 4,
  Monster: 4,
  Resource: 5,
  Others: 5,
  Other: 6,
};

export function priorityOf(marker: Pick<MapMarker, "category">): number {
  return CATEGORY_PRIORITY[marker.category] ?? 9;
}

/**
 * Chart-pixel zoom that fits ``MINI_VIEW_PIXELS`` across the shorter side of
 * the overlay. Mirrors the main map's tile convention (z=maxZoom is native).
 */
export function followZoom(
  maxZoom: number,
  size: { x: number; y: number },
): number {
  const side = Math.max(120, Math.min(size.x, size.y));
  return Math.max(0, Math.min(maxZoom, maxZoom + Math.log2(side / MINI_VIEW_PIXELS)));
}

/**
 * Markers worth drawing in the mini-map: inside ``radius`` of ``centre``,
 * highest-priority first, capped at ``limit``. Ties keep chart order.
 */
export function nearbyMarkers(
  markers: MapMarker[],
  centre: { x: number; y: number } | null,
  radius: number = MINI_VIEW_PIXELS * 1.4,
  limit: number = MAX_NEARBY_MARKERS,
): MapMarker[] {
  if (!centre) return [];
  const inside = markers.filter(
    (marker) =>
      Math.abs(marker.x - centre.x) <= radius &&
      Math.abs(marker.y - centre.y) <= radius,
  );
  if (inside.length <= limit) return inside;
  // Stable sort by priority: equal priorities keep their original order.
  return inside
    .map((marker, index) => ({ marker, index, priority: priorityOf(marker) }))
    .sort((a, b) => a.priority - b.priority || a.index - b.index)
    .slice(0, limit)
    .map((entry) => entry.marker);
}

/** Key that changes when the drawn marker set should be rebuilt. */
export function nearbyKey(
  region: string,
  centre: { x: number; y: number } | null,
  radius: number,
  count: number,
  collected: number,
): string {
  if (!centre) return `${region}:none:${count}:${collected}`;
  return `${region}:${Math.round(centre.x / radius)}:${Math.round(centre.y / radius)}:${count}:${collected}`;
}

/** Chart-pixel box currently on screen (Leaflet latlng -> chart pixels). */
export interface ChartBounds {
  minX: number;
  minY: number;
  maxX: number;
  maxY: number;
}

/**
 * Markers inside the viewport plus a margin, like the in-game minimap: only
 * what is around the player is drawn, so the cost scales with the screen and
 * not with the whole chart. Priority order and the cap come from
 * :func:`nearbyMarkers`.
 */
export function markersInBounds(
  markers: MapMarker[],
  bounds: ChartBounds,
  pad: number = 0.25,
  limit: number = MAX_NEARBY_MARKERS,
): MapMarker[] {
  const dx = (bounds.maxX - bounds.minX) * pad;
  const dy = (bounds.maxY - bounds.minY) * pad;
  const minX = bounds.minX - dx;
  const maxX = bounds.maxX + dx;
  const minY = bounds.minY - dy;
  const maxY = bounds.maxY + dy;
  const inside = markers.filter(
    (marker) =>
      marker.x >= minX && marker.x <= maxX && marker.y >= minY && marker.y <= maxY,
  );
  if (inside.length <= limit) return inside;
  return inside
    .map((marker, index) => ({ marker, index, priority: priorityOf(marker) }))
    .sort((a, b) => a.priority - b.priority || a.index - b.index)
    .slice(0, limit)
    .map((entry) => entry.marker);
}

/**
 * Stable key for the visible marker set (region + rounded viewport).
 *
 * ``collected`` may be a count or the actual ids; passing the ids means
 * toggling one marker on an already-collected count still refreshes the
 * sprites (normally the marker set is cleared and rebuilt on every toggle).
 */
export function boundsKey(
  region: string,
  bounds: ChartBounds | null,
  count: number,
  collected: number | Iterable<string>,
): string {
  if (!bounds) return `${region}:none:${count}:${collected}`;
  const step = 64;
  return [
    region,
    Math.round(bounds.minX / step),
    Math.round(bounds.minY / step),
    Math.round(bounds.maxX / step),
    Math.round(bounds.maxY / step),
    count,
    typeof collected === "number"
      ? collected
      : [...collected].sort().join(","),
  ].join(":");
}

/**
 * Whether a Leaflet zoom event came from the user (wheel, pinch, double tap,
 * zoom control) rather than a programmatic ``setView``/``fitBounds``.
 */
export function isUserZoomEvent(event: L.LeafletEvent): boolean {
  const source = (event as unknown as { srcEvent?: Event }).srcEvent;
  return Boolean(source);
}
