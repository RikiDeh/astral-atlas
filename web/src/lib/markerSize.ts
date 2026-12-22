/**
 * Marker icon size on the mini-map, in CSS pixels.
 *
 * The overlay shows a few thousand chart pixels across ~360 px, so a fixed
 * 22 px icon covered a huge chunk of the map when zoomed out (markers overlap
 * into a blob). The size now shrinks as the map zooms out and grows when the
 * user zooms in, clamped so it never becomes unreadable or oversized.
 */
export function markerIconSize(zoom: number, maxZoom: number): number {
  if (!Number.isFinite(zoom) || !Number.isFinite(maxZoom)) return 18;
  // Zoom distance from the native (most detailed) level.
  const detail = Math.max(0, maxZoom - zoom);
  // 22 px at native zoom (the old fixed size), ~15 px at follow zoom and
  // 8 px when the whole chart is visible.
  const size = 22 - detail * 2.6;
  return Math.round(Math.max(8, Math.min(22, size)));
}
