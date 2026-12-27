import { describe, expect, it } from "vitest";
import { markerIconSize } from "./markerSize";
import {
  boundsKey,
  followZoom,
  isUserZoomEvent,
  markersInBounds,
  nearbyKey,
  nearbyMarkers,
  priorityOf,
} from "./miniMap";
import type { MapMarker } from "./types";

function marker(id: string, category: string, x = 0, y = 0): MapMarker {
  return { id, name: id, category, x, y };
}

describe("followZoom", () => {
  it("fits the mini view across the shorter side", () => {
    // 360 px wide window -> side 360, so the chart shrinks by log2(360/2400).
    expect(followZoom(6, { x: 360, y: 400 })).toBeCloseTo(6 + Math.log2(360 / 2400));
  });

  it("never goes below zero or above the native zoom", () => {
    expect(followZoom(1, { x: 360, y: 400 })).toBe(0);
    expect(followZoom(6, { x: 20000, y: 20000 })).toBe(6);
  });

  it("uses a minimum side so a tiny overlay still zooms sensibly", () => {
    expect(followZoom(6, { x: 10, y: 10 })).toBeCloseTo(6 + Math.log2(120 / 2400));
  });
});

describe("priorityOf", () => {
  it("ranks waypoints and chests above monsters and unknowns", () => {
    expect(priorityOf(marker("a", "Waypoint"))).toBeLessThan(
      priorityOf(marker("b", "Chest")),
    );
    expect(priorityOf(marker("c", "Monster"))).toBeGreaterThan(
      priorityOf(marker("d", "Chest")),
    );
    expect(priorityOf(marker("e", "Something new"))).toBe(9);
  });
});

describe("nearbyMarkers", () => {
  it("returns nothing without a centre", () => {
    expect(nearbyMarkers([marker("a", "Chest")], null)).toEqual([]);
  });

  it("keeps only markers inside the radius box", () => {
    const markers = [
      marker("near", "Chest", 100, 100),
      marker("edge", "Chest", 1500, 0),
      marker("far", "Chest", 5000, 0),
    ];
    const result = nearbyMarkers(markers, { x: 0, y: 0 }, 2000);
    expect(result.map((item) => item.id)).toEqual(["near", "edge"]);
  });

  it("caps the list with the highest-priority markers first", () => {
    const markers = [
      marker("m1", "Monster"),
      marker("w1", "Waypoint"),
      marker("c1", "Chest"),
      marker("m2", "Monster"),
    ];
    const result = nearbyMarkers(markers, { x: 0, y: 0 }, 2000, 2);
    expect(result.map((item) => item.id)).toEqual(["w1", "c1"]);
  });

  it("keeps chart order for equal priorities", () => {
    const markers = [marker("first", "Chest"), marker("second", "Chest")];
    expect(nearbyMarkers(markers, { x: 0, y: 0 }, 2000, 1)[0].id).toBe("first");
  });
});

describe("nearbyKey", () => {
  it("changes when the marker bucket or collected count changes", () => {
    const base = nearbyKey("main", { x: 0, y: 0 }, 100, 3, 1);
    expect(nearbyKey("main", { x: 0, y: 0 }, 100, 3, 1)).toBe(base);
    expect(nearbyKey("main", { x: 40, y: 0 }, 100, 3, 1)).toBe(base);
    expect(nearbyKey("main", { x: 99, y: 0 }, 100, 3, 1)).not.toBe(base);
    expect(nearbyKey("main", { x: 0, y: 0 }, 100, 4, 1)).not.toBe(base);
    expect(nearbyKey("main", { x: 0, y: 0 }, 100, 3, 2)).not.toBe(base);
  });

  it("has a stable value without a position", () => {
    expect(nearbyKey("main", null, 100, 0, 0)).toBe("main:none:0:0");
  });
});

describe("isUserZoomEvent", () => {
  it("detects wheel/pinch events but not programmatic zooms", () => {
    expect(isUserZoomEvent({ srcEvent: new Event("wheel") } as never)).toBe(true);
    expect(isUserZoomEvent({} as never)).toBe(false);
  });
});

describe("markersInBounds", () => {
  const bounds = { minX: 0, minY: 0, maxX: 1000, maxY: 1000 };

  it("keeps only markers inside the viewport plus margin", () => {
    const markers = [
      marker("inside", "Chest", 500, 500),
      marker("edge", "Chest", 1100, 500),
      marker("far", "Chest", 5000, 5000),
    ];
    const result = markersInBounds(markers, bounds, 0.25);
    expect(result.map((item) => item.id)).toEqual(["inside", "edge"]);
  });

  it("caps by priority like the nearby list", () => {
    const markers = [
      marker("monster", "Monster", 10, 10),
      marker("waypoint", "Waypoint", 20, 20),
      marker("chest", "Chest", 30, 30),
    ];
    expect(markersInBounds(markers, bounds, 0, 2).map((m) => m.id)).toEqual([
      "waypoint",
      "chest",
    ]);
  });

  it("returns nothing for an empty marker list", () => {
    expect(markersInBounds([], bounds)).toEqual([]);
  });
});

describe("boundsKey", () => {
  it("changes when the viewport moves to another rounded bucket", () => {
    const base = boundsKey("main", { minX: 0, minY: 0, maxX: 64, maxY: 64 }, 3, 1);
    expect(boundsKey("main", { minX: 0, minY: 0, maxX: 64, maxY: 64 }, 3, 1)).toBe(base);
    expect(
      boundsKey("main", { minX: 500, minY: 0, maxX: 564, maxY: 64 }, 3, 1),
    ).not.toBe(base);
  });

  it("has a stable value without bounds", () => {
    expect(boundsKey("main", null, 0, 0)).toBe("main:none:0:0");
  });

  it("tracks the exact collected ids, not only their count", () => {
    const bounds = { minX: 0, minY: 0, maxX: 64, maxY: 64 };
    const first = boundsKey("main", bounds, 3, new Set(["1:1", "1:2"]));
    const second = boundsKey("main", bounds, 3, new Set(["1:1", "1:3"]));
    expect(first).not.toBe(second);
    expect(boundsKey("main", bounds, 3, ["1:2", "1:1"])).toBe(first);
  });
});

describe("markerIconSize", () => {
  it("shrinks icons as the map zooms out and grows them when zooming in", () => {
    const native = markerIconSize(6, 6);
    const halfway = markerIconSize(4, 6);
    const far = markerIconSize(0, 6);
    expect(native).toBeGreaterThan(halfway);
    expect(halfway).toBeGreaterThan(far);
  });

  it("stays readable and bounded", () => {
    expect(markerIconSize(-10, 6)).toBeGreaterThanOrEqual(8);
    expect(markerIconSize(6, 6)).toBeLessThanOrEqual(22);
    expect(markerIconSize(Number.NaN, 6)).toBe(18);
  });

  it("is noticeably smaller at the follow zoom and when fully zoomed out", () => {
    // 360 px overlay -> followZoom(6, 360) ~= 3.26, i.e. ~2.74 levels out.
    expect(markerIconSize(3.26, 6)).toBeLessThan(18);
    expect(markerIconSize(0, 6)).toBe(8);
  });
});
