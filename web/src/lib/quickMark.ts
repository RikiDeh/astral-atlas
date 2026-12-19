import type { MapMarker } from "./types";

/**
 * Search radius for the quick-mark hotkey, in chart pixels. The charts range
 * from ~4k to ~14k px wide, so the radius scales with the chart width.
 */
export function quickMarkRadius(mapWidth: number): number {
  if (!Number.isFinite(mapWidth) || mapWidth <= 0) return 80;
  return Math.max(60, Math.min(240, mapWidth * 0.008));
}

export interface QuickMarkResult {
  marker: MapMarker;
  distance: number;
}

/**
 * Nearest marker to a point, within ``radius`` chart pixels. Markers already
 * marked as found still participate so the hotkey can toggle them back.
 */
export function nearestMarker(
  markers: MapMarker[],
  point: { x: number; y: number } | null,
  radius: number,
): QuickMarkResult | null {
  if (!point) return null;
  let best: QuickMarkResult | null = null;
  for (const marker of markers) {
    const dx = marker.x - point.x;
    const dy = marker.y - point.y;
    const distance = Math.hypot(dx, dy);
    if (distance > radius) continue;
    if (best === null || distance < best.distance) {
      best = { marker, distance };
    }
  }
  return best;
}
