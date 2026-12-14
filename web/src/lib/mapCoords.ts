import L from "leaflet";

/** Map pixel (origin top-left, y down) -> Leaflet CRS.Simple latlng. */
export function toLatLng(x: number, y: number): L.LatLngTuple {
  return [-y, x];
}

export function roundCoord(value: number | null | undefined): string {
  return typeof value === "number" && Number.isFinite(value)
    ? value.toFixed(1)
    : "—";
}

/** Stable category colour, shared by markers and filter chips. */
const PALETTE = [
  "#d8b56a",
  "#59d6bd",
  "#7aa2ff",
  "#e58f6b",
  "#c791e6",
  "#9ccc65",
  "#e0cd8a",
];

export function categoryColor(category: string): string {
  let hash = 0;
  for (let index = 0; index < category.length; index += 1) {
    hash = (hash * 31 + category.charCodeAt(index)) >>> 0;
  }
  return PALETTE[hash % PALETTE.length];
}

export function formatAge(ageMs: number | null): string {
  if (ageMs === null) return "—";
  if (ageMs < 1000) return "<1s";
  if (ageMs < 60_000) return `${(ageMs / 1000).toFixed(1)}s`;
  return `${Math.floor(ageMs / 60_000)}m`;
}

export function defaultWsUrl(): string {
  const hostname =
    typeof window !== "undefined" && window.location.hostname
      ? window.location.hostname
      : "127.0.0.1";
  const protocol =
    typeof window !== "undefined" && window.location.protocol === "https:"
      ? "wss"
      : "ws";
  return `${protocol}://${hostname}:8765`;
}
