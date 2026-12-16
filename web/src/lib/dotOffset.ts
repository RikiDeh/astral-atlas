/** Per-map correction applied to the live dot, remembered in localStorage. */

export interface DotOffset {
  x: number;
  y: number;
}

const STORAGE_KEY = "wuwa.dotOffsets";

function readAll(): Record<string, DotOffset> {
  try {
    const raw = window.localStorage.getItem(STORAGE_KEY);
    if (!raw) return {};
    const data = JSON.parse(raw) as Record<string, unknown>;
    const result: Record<string, DotOffset> = {};
    for (const [key, value] of Object.entries(data)) {
      if (typeof value !== "object" || value === null) continue;
      const record = value as Record<string, unknown>;
      const x = typeof record.x === "number" && Number.isFinite(record.x) ? record.x : 0;
      const y = typeof record.y === "number" && Number.isFinite(record.y) ? record.y : 0;
      if (x !== 0 || y !== 0) result[key] = { x, y };
    }
    return result;
  } catch {
    return {};
  }
}

function writeAll(offsets: Record<string, DotOffset>): void {
  try {
    const pruned: Record<string, DotOffset> = {};
    for (const [key, value] of Object.entries(offsets)) {
      if (value.x !== 0 || value.y !== 0) pruned[key] = value;
    }
    window.localStorage.setItem(STORAGE_KEY, JSON.stringify(pruned));
  } catch {
    // Storage is optional; the offset simply is not remembered.
  }
}

export function loadDotOffset(region: string | null): DotOffset {
  if (!region) return { x: 0, y: 0 };
  return readAll()[region] ?? { x: 0, y: 0 };
}

/** Every saved offset, keyed by map id (used to seed app state). */
export function loadAllDotOffsets(): Record<string, DotOffset> {
  return readAll();
}

export function saveDotOffset(region: string, offset: DotOffset): void {
  const all = readAll();
  all[region] = offset;
  writeAll(all);
}

export function clearDotOffset(region: string): void {
  const all = readAll();
  delete all[region];
  writeAll(all);
}
