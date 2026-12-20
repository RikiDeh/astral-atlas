import { describe, expect, it } from "vitest";
import {
  followZoom,
  isUserZoomEvent,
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
