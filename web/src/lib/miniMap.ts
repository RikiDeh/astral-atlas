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

/**
 * Whether a Leaflet zoom event came from the user (wheel, pinch, double tap,
 * zoom control) rather than a programmatic ``setView``/``fitBounds``.
 */
export function isUserZoomEvent(event: L.LeafletEvent): boolean {
  const source = (event as unknown as { srcEvent?: Event }).srcEvent;
  return Boolean(source);
}
