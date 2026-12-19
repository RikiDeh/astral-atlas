import type { MapRegion, TrackerPayload } from "./types";

/** Old Kuro region ids that map onto the appsample chart catalog. */
export const LEGACY_MAP_ALIASES: Record<string, string> = {
  huanglong: "main",
  jinzhou: "main",
  blackshores: "main",
  overworld: "main",
  laguna: "rinascita",
  lowervault: "vault",
  qiqiu: "septimont",
  roysurface: "roya",
  darkplain: "dimmr",
  mengshutianluo: "simulacrum",
  timeriftruins: "tethys",
};

/** Project the raw HUD coordinate through a chart's HUD -> pixel affine. */
export function projectHud(
  region: MapRegion,
  world: { x: number; y: number } | null | undefined,
): { x: number; y: number } | null {
  if (!world || !region.hudToChart) return null;
  const { A, t } = region.hudToChart;
  const x = A[0][0] * world.x + A[0][1] * world.y + t[0];
  const y = A[1][0] * world.x + A[1][1] * world.y + t[1];
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  if (x < 0 || y < 0 || x > region.width || y > region.height) return null;
  return { x, y };
}

/** Place a tracker payload on a display map using its member-region offsets. */
export function matchOnMap(
  region: MapRegion,
  payload: TrackerPayload | null,
): { x: number; y: number } | null {
  if (!payload) return null;
  const matches = payload.matches ?? [];
  for (const member of region.members) {
    const match = matches.find((item) => item.region === member.region);
    if (match) {
      return { x: match.x + member.offsetX, y: match.y + member.offsetY };
    }
    // Backward compatibility with a tracker that does not publish matches yet.
    if (
      matches.length === 0 &&
      payload.region === member.region &&
      payload.x !== null &&
      payload.y !== null
    ) {
      return {
        x: payload.x + member.offsetX,
        y: payload.y + member.offsetY,
      };
    }
  }
  // Older tracker payloads without chart matches still carry the raw HUD
  // coordinate; place it with the chart's published affine.
  if (matches.length === 0) return projectHud(region, payload.world);
  return null;
}

/** Map every source region id to the display chart that owns it. */
export function buildMapForSource(regions: MapRegion[]): Map<string, string> {
  const lookup = new Map<string, string>();
  for (const item of regions) {
    lookup.set(item.region, item.region);
    for (const member of item.members) {
      if (!lookup.has(member.region)) lookup.set(member.region, item.region);
    }
  }
  return lookup;
}

/**
 * Chart that should show ``payload``: the region that owns the player's
 * current fix, mapped onto the big display chart. ``null`` without a fix.
 */
export function playerTargetChart(
  payload: TrackerPayload | null,
  mapForSource: Map<string, string>,
): string | null {
  if (payload === null) return null;
  const matches = payload.matches ?? [];
  const source = payload.region ?? matches[0]?.region ?? null;
  if (!source) return null;
  return mapForSource.get(source) ?? null;
}
