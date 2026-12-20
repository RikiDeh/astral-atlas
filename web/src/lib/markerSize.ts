/**
 * Marker icon size on the mini-map, in CSS pixels.
 *
 * The overlay shows a few thousand chart pixels across ~360 px, so a fixed
 * 24 px icon covered a huge chunk of the map when zoomed out (markers overlap
 * into a blob). The size now shrinks as the map zooms out and grows when the
 * user zooms in, clamped so it never becomes unreadable or oversized.
 */
export function markerIconSize(zoom: number, maxZoom: number): number {
  if (!Number.isFinite(zoom) || !Number.isFinite(maxZoom)) return 18;
  // zoom distance from the native (most detailed) level
  const detail = Math.max(0, maxZoom - zoom);
  // 1 chart-px-per-screen-px at maxZoom -> 24 px; half the detail -> ~16 px.
  const size = 24 - detail * 2.2;
  return Math.round(Math.max(10, Math.min(26, size)));
}
