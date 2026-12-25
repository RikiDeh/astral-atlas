import { describe, expect, it } from "vitest";
import {
  buildMapForSource,
  matchOnMap,
  playerTargetChart,
  projectHud,
} from "./mapMatch";
import type { MapRegion, TrackerPayload } from "./types";

function region(
  id: string,
  width: number,
  height: number,
  overrides: Partial<MapRegion> = {},
): MapRegion {
  return {
    region: id,
    label: id,
    group: "Atlas",
    kind: "overworld",
    width,
    height,
    maxZoom: 5,
    minZoom: 0,
    tileCount: 1,
    tilesPath: `/tiles/${id}/{z}/{x}/{y}.webp`,
    markersPath: `/markers/${id}.json`,
    members: [{ region: id, offsetX: 0, offsetY: 0 }],
    ...overrides,
  };
}

function locked(regionId: string, x: number, y: number): TrackerPayload {
  return {
    x,
    y,
    world: { x, y, z: 0 },
    confidence: 0.9,
    state: "LOCKED",
    timestamp: 1,
    region: regionId,
    matches: [{ region: regionId, x, y }],
  };
}

const REGIONS: MapRegion[] = [
  region("main", 12800, 13824),
  region("rinascita", 6400, 6912),
  region("mengzhou", 7680, 5120),
  region("multi", 4096, 4096, {
    members: [
      { region: "a", offsetX: 10, offsetY: 20 },
      { region: "b", offsetX: 30, offsetY: 40 },
    ],
  }),
];

describe("playerTargetChart", () => {
  const mapForSource = buildMapForSource(REGIONS);

  it("switches the mini-map chart as the player enters another region", () => {
    expect(playerTargetChart(locked("main", 100, 200), mapForSource)).toBe("main");
    expect(playerTargetChart(locked("rinascita", 10, 20), mapForSource)).toBe(
      "rinascita",
    );
    expect(playerTargetChart(locked("mengzhou", 1, 2), mapForSource)).toBe(
      "mengzhou",
    );
    // Moving back to Huanglong also follows.
    expect(playerTargetChart(locked("main", 100, 200), mapForSource)).toBe("main");
  });

  it("falls back to the first match and maps member regions to the display chart", () => {
    const payload: TrackerPayload = {
      ...locked("b", 5, 6),
      region: null,
      matches: [{ region: "b", x: 5, y: 6 }],
    };
    expect(playerTargetChart(payload, mapForSource)).toBe("multi");
    expect(mapForSource.get("a")).toBe("multi");
  });

  it("returns null when the tracker has no fix yet", () => {
    expect(playerTargetChart(null, mapForSource)).toBeNull();
    expect(
      playerTargetChart(
        {
          x: null,
          y: null,
          confidence: 0,
          state: "SEARCHING",
          timestamp: 1,
          region: null,
          matches: [],
        },
        mapForSource,
      ),
    ).toBeNull();
  });
});

describe("matchOnMap", () => {
  it("places the live pin on the active chart with member offsets", () => {
    const multi = REGIONS[3];
    const payload: TrackerPayload = {
      ...locked("b", 100, 200),
      matches: [{ region: "b", x: 100, y: 200 }],
    };
    expect(matchOnMap(multi, payload)).toEqual({ x: 130, y: 240 });
  });

  it("returns null when the active chart has no match for the payload", () => {
    expect(matchOnMap(REGIONS[0], locked("rinascita", 1, 2))).toBeNull();
  });

  it("projects legacy payloads with the chart affine", () => {
    const chart = region("legacy", 1000, 1000, {
      hudToChart: {
        A: [
          [2, 0],
          [0, 2],
        ],
        t: [10, 20],
      },
    });
    expect(projectHud(chart, { x: 5, y: 10 })).toEqual({ x: 20, y: 40 });
    const payload: TrackerPayload = {
      x: null,
      y: null,
      world: { x: 5, y: 10, z: 0 },
      confidence: 0.8,
      state: "LOCKED",
      timestamp: 1,
      region: "legacy",
      matches: [],
    };
    expect(matchOnMap(chart, payload)).toEqual({ x: 20, y: 40 });
  });
});
