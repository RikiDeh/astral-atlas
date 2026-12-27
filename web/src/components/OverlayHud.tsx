import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import { stateLabel } from "./StatusBadge";
import { useCollected } from "../hooks/useCollected";
import { useTrackerSocket } from "../hooks/useTrackerSocket";
import { defaultWsUrl, roundCoord, toLatLng } from "../lib/mapCoords";
import { loadAllDotOffsets } from "../lib/dotOffset";
import {
  loadRegionMarkers,
  loadRegions,
  type MarkersLoad,
} from "../lib/mapData";
import {
  buildMapForSource,
  matchOnMap,
  playerTargetChart,
} from "../lib/mapMatch";
import { drawFoundBadge, getMarkerSprites } from "../lib/markerSprites";
import { markerIconSize } from "../lib/markerSize";
import { useWindowDrag } from "../hooks/useWindowDrag";
import {
  boundsKey,
  followZoom,
  isUserZoomEvent,
  markersInBounds,
  type ChartBounds,
} from "../lib/miniMap";
import type {
  ConnectionStatus,
  MapMarker,
  MapRegion,
  TrackState,
} from "../lib/types";

const WS_STORAGE_KEY = "wuwa.wsUrl";
const MAP_STORAGE_KEY = "wuwa.activeMap";

/** After this long without a manual pan/zoom the view snaps back to follow. */
const FOLLOW_RESUME_MS = 6000;

function isOverviewMarker(marker: MapMarker): boolean {
  if (marker.category === "Waypoint") return true;
  return marker.type === "z1" || marker.type === "z2" || marker.type === "z3";
}

/**
 * Canvas renderer that tolerates a late animation frame during map teardown.
 *
 * Leaflet can run a queued canvas redraw after the renderer's 2D context has
 * been deleted when the chart switches; the stock ``_clear``/``_draw`` then
 * throw on the missing context.
 */
class SafeCanvas extends L.Canvas {
  _clear() {
    if (!(this as unknown as { _ctx?: CanvasRenderingContext2D })._ctx) return;
    (L.Canvas.prototype as unknown as { _clear: () => void })._clear.call(this);
  }

  _draw() {
    if (!(this as unknown as { _ctx?: CanvasRenderingContext2D })._ctx) return;
    (L.Canvas.prototype as unknown as { _draw: () => void })._draw.call(this);
  }
}

/** Marker layer entry that draws the cached sprite on Leaflet's canvas. */
class SpriteMarker extends L.CircleMarker {
  sprite: HTMLImageElement | null = null;
  spriteSize = 22;
  spriteFound = false;

  setSprite(sprite: HTMLImageElement, size: number, found = false) {
    this.sprite = sprite;
    this.spriteSize = size;
    this.spriteFound = found;
    this.redraw();
  }

  _updatePath() {
    const renderer = (this as unknown as { _renderer?: L.Canvas & { _ctx?: CanvasRenderingContext2D } })
      ._renderer;
    const point = (this as unknown as { _point?: L.Point })._point;
    const ctx = renderer?._ctx;
    if (ctx && point && this.sprite && this.sprite.complete && this.sprite.naturalWidth > 0) {
      const half = this.spriteSize / 2;
      // Pins anchor bottom-centre: draw so the tip sits on the coordinate.
      ctx.save();
      if (this.spriteFound) ctx.globalAlpha *= 0.42;
      ctx.drawImage(this.sprite, point.x - half, point.y - this.spriteSize, this.spriteSize, this.spriteSize);
      ctx.restore();
      if (this.spriteFound) {
        drawFoundBadge(
          ctx,
          point.x + half - this.spriteSize * 0.14,
          point.y - this.spriteSize + this.spriteSize * 0.12,
          Math.max(8, this.spriteSize * 0.46),
        );
      }
      return;
    }
    const proto = L.CircleMarker.prototype as unknown as { _updatePath?: () => void };
    proto._updatePath?.call(this);
  }
}

function resolveOverlayWsUrl(desktopPort: number | null): string {
  if (typeof window === "undefined") return defaultWsUrl();
  const override = new URLSearchParams(window.location.search).get("ws");
  if (override && /^wss?:\/\//.test(override)) return override;
  if (desktopPort !== null) {
    const hostname = window.location.hostname || "127.0.0.1";
    const protocol = window.location.protocol === "https:" ? "wss" : "ws";
    return `${protocol}://${hostname}:${desktopPort}`;
  }
  try {
    const stored = window.localStorage.getItem(WS_STORAGE_KEY);
    if (stored && /^wss?:\/\//.test(stored)) return stored;
  } catch {
    // Storage is optional.
  }
  return defaultWsUrl();
}

function useDesktopPort(): number | null {
  const [port, setPort] = useState<number | null>(null);
  useEffect(() => {
    let cancelled = false;
    void fetch("/app-config.json", { cache: "no-store" })
      .then((response) => (response.ok ? response.json() : null))
      .then((data: unknown) => {
        if (cancelled || typeof data !== "object" || data === null) return;
        const value = (data as Record<string, unknown>).trackerPort;
        if (typeof value === "number" && Number.isFinite(value) && value > 0) {
          setPort(value);
        }
      })
      .catch(() => {
        // Not in the desktop shell.
      });
    return () => {
      cancelled = true;
    };
  }, []);
  return port;
}

const CONNECTION_COPY: Record<ConnectionStatus, string> = {
  connecting: "Linking",
  open: "Live",
  closed: "No link",
};

function storedMapId(): string | null {
  try {
    return window.localStorage.getItem(MAP_STORAGE_KEY);
  } catch {
    return null;
  }
}

function miniPin(state: TrackState): L.DivIcon {
  const modifier = state.toLowerCase().replaceAll("_", "-");
  return L.divIcon({
    className: "mini-live-shell",
    html: `<div class="mini-live mini-live--${modifier}"><span class="mini-live__pulse"></span><span class="mini-live__dot"></span></div>`,
    iconSize: [28, 28],
    iconAnchor: [14, 14],
  });
}

/**
 * Compact always-on-top mini-map rendered when the desktop shell opens the
 * overlay window with ``?overlay=1``.
 *
 * It is a scaled-down version of the main map: the chart that owns the live
 * fix is shown with its real marker icons, the view follows the player, and a
 * manual pan/zoom is respected for a few seconds before following resumes.
 * Nearby markers are capped and prioritised so a 13k-marker chart stays cheap.
 */
export function OverlayHud() {
  const desktopPort = useDesktopPort();
  const wsUrl = useMemo(() => resolveOverlayWsUrl(desktopPort), [desktopPort]);
  const { payload, status } = useTrackerSocket(wsUrl);
  const { collected, toggle } = useCollected();
  const [regions, setRegions] = useState<MapRegion[]>([]);
  const [regionId, setRegionId] = useState<string | null>(null);
  const [markersLoad, setMarkersLoad] = useState<{
    regionId: string | null;
    load: MarkersLoad;
  } | null>(null);
  const [manual, setManual] = useState(false);
  const [zoomLevel, setZoomLevel] = useState(0);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const tileRef = useRef<L.TileLayer | null>(null);
  const liveRef = useRef<L.Marker | null>(null);
  const nearRef = useRef<L.LayerGroup | null>(null);
  const rendererRef = useRef<L.Canvas | null>(null);
  const spritesRef = useRef<Map<string, SpriteMarker>>(new Map());
  const markersRef = useRef<MapMarker[]>([]);
  const activeRegionRef = useRef<MapRegion | null>(null);
  const lastNearKey = useRef<string>("");
  const resumeTimer = useRef<number | null>(null);
  const manualRef = useRef(false);
  manualRef.current = manual;
  const collectedRef = useRef(collected);
  collectedRef.current = collected;
  const toggleRef = useRef(toggle);
  toggleRef.current = toggle;

  const mapForSource = useMemo(() => buildMapForSource(regions), [regions]);

  // Remember a manual pan for a few seconds, then resume following.
  const noteManual = useCallback(() => {
    setManual(true);
    if (resumeTimer.current !== null) window.clearTimeout(resumeTimer.current);
    resumeTimer.current = window.setTimeout(() => setManual(false), FOLLOW_RESUME_MS);
  }, []);

  const positionRef = useRef<{ x: number; y: number } | null>(null);

  const followPlayer = useCallback(() => {
    setManual(false);
    if (resumeTimer.current !== null) window.clearTimeout(resumeTimer.current);
    resumeTimer.current = null;
    const map = mapRef.current;
    const current = positionRef.current;
    if (!map || current === null) return;
    map.setView(
      toLatLng(current.x, current.y),
      followZoom(map.getMaxZoom(), map.getSize()),
      { animate: true },
    );
  }, []);

  useEffect(
    () => () => {
      if (resumeTimer.current !== null) window.clearTimeout(resumeTimer.current);
    },
    [],
  );

  // Load the chart catalog once; the overlay never changes it by hand.
  useEffect(() => {
    let cancelled = false;
    void loadRegions().then((result) => {
      if (cancelled || !result.available) return;
      setRegions(result.regions);
    });
    return () => {
      cancelled = true;
    };
  }, []);

  // Follow the player: switch to the chart that owns the fix, unless the
  // player is not on any known chart (keep the last chart then).
  useEffect(() => {
    const target = playerTargetChart(payload, mapForSource);
    if (!target) return;
    setRegionId((current) => (current === target ? current : target));
  }, [payload, mapForSource]);

  // Seed the chart from localStorage until the tracker reports a fix.
  useEffect(() => {
    if (regionId !== null || regions.length === 0) return;
    const saved = storedMapId();
    const match = regions.find(
      (item) => item.region === saved || item.region === "main",
    );
    setRegionId(match?.region ?? regions[0].region);
  }, [regions, regionId]);

  // Load the active chart's markers only when the chart changes.
  useEffect(() => {
    if (regionId === null) return;
    const region = regions.find((item) => item.region === regionId);
    if (!region) return;
    let cancelled = false;
    void loadRegionMarkers(region.markersPath).then((load) => {
      if (!cancelled) setMarkersLoad({ regionId: region.region, load });
    });
    return () => {
      cancelled = true;
    };
  }, [regionId, regions]);

  const activeRegion =
    regions.find((item) => item.region === regionId) ?? null;
  const activeMarkers =
    markersLoad !== null && activeRegion !== null &&
    markersLoad.regionId === activeRegion.region
      ? markersLoad.load.markers
      : [];
  const position =
    activeRegion === null ? null : matchOnMap(activeRegion, payload);
  positionRef.current = position;
  markersRef.current = activeMarkers;
  activeRegionRef.current = activeRegion;

  // Create the Leaflet map once per chart. Pan/zoom by the user is allowed and
  // pauses following; Leaflet's own tiles/markers are added below.
  useEffect(() => {
    if (!containerRef.current || activeRegion === null) return;
    const crs = L.extend({}, L.CRS.Simple, {
      transformation: new L.Transformation(
        1 / 2 ** activeRegion.maxZoom,
        0,
        -1 / 2 ** activeRegion.maxZoom,
        0,
      ),
    }) as L.CRS;
    const map = L.map(containerRef.current, {
      crs,
      minZoom: 0,
      maxZoom: activeRegion.maxZoom,
      zoomSnap: 0.25,
      zoomDelta: 0.5,
      zoomControl: false,
      attributionControl: false,
      doubleClickZoom: false,
      scrollWheelZoom: true,
      boxZoom: false,
      keyboard: false,
      touchZoom: true,
      dragging: true,
      maxBoundsViscosity: 1.0,
    });
    mapRef.current = map;
    const bounds = L.latLngBounds(
      toLatLng(0, activeRegion.height),
      toLatLng(activeRegion.width, 0),
    );
    map.fitBounds(bounds, { animate: false });
    map.setMaxBounds(bounds.pad(0.5));
    nearRef.current = L.layerGroup().addTo(map);
    // One canvas renderer per chart: marker rebuilds during panning reuse it
    // instead of leaking a fresh canvas, and it is removed cleanly with the map
    // when the player moves to another chart.
    rendererRef.current = new SafeCanvas({ padding: 0.5 }).addTo(map);
    spritesRef.current.clear();
    lastNearKey.current = "";
    setZoomLevel(map.getZoom());
    map.on("dragstart", noteManual);
    // Clicking a visible marker marks/unmarks it as collected. The canvas
    // markers are non-interactive, so hit-test the drawn sprites instead.
    map.on("click", (event: L.LeafletMouseEvent) => {
      const point = event.containerPoint;
      let bestId: string | null = null;
      let bestDistance = Number.POSITIVE_INFINITY;
      spritesRef.current.forEach((sprite, id) => {
        const markerPoint = map.latLngToContainerPoint(sprite.getLatLng());
        const half = sprite.spriteSize / 2;
        // Sprites are anchored bottom-centre; hit-test the whole drawn icon
        // (plus a small margin) instead of only the tip coordinate.
        if (
          point.x < markerPoint.x - half - 2 ||
          point.x > markerPoint.x + half + 2 ||
          point.y < markerPoint.y - sprite.spriteSize - 2 ||
          point.y > markerPoint.y + 2
        ) {
          return;
        }
        const distance = Math.hypot(
          point.x - markerPoint.x,
          point.y - (markerPoint.y - half),
        );
        if (distance < bestDistance) {
          bestDistance = distance;
          bestId = id;
        }
      });
      if (bestId !== null) toggleRef.current(bestId);
    });
    // A wheel/pinch is a user gesture; programmatic setView is not.
    map.on("zoomstart", (event: L.LeafletEvent) => {
      if (isUserZoomEvent(event)) noteManual();
    });
    map.on("zoomend", () => setZoomLevel(map.getZoom()));
    map.invalidateSize();
    const observer =
      typeof ResizeObserver !== "undefined"
        ? new ResizeObserver(() => map.invalidateSize())
        : null;
    observer?.observe(containerRef.current);
    return () => {
      observer?.disconnect();
      liveRef.current = null;
      nearRef.current = null;
      rendererRef.current = null;
      spritesRef.current.clear();
      tileRef.current = null;
      map.off();
      map.remove();
      mapRef.current = null;
    };
  }, [activeRegion?.region, noteManual]);

  // Swap the tile pyramid when the chart changes.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || activeRegion === null) return;
    tileRef.current?.remove();
    const tiles = L.tileLayer(activeRegion.tilesPath, {
      tileSize: 256,
      minZoom: 0,
      maxZoom: activeRegion.maxZoom,
      maxNativeZoom: activeRegion.maxZoom,
      noWrap: true,
      bounds: L.latLngBounds(
        toLatLng(0, activeRegion.height),
        toLatLng(activeRegion.width, 0),
      ),
      keepBuffer: 1,
      updateWhenIdle: true,
    });
    // Reject the fractional edge tiles the pyramid never generated.
    type TileGrid = L.GridLayer & { _isValidTile?: (coords: L.Coords) => boolean };
    const grid = tiles as TileGrid;
    const baseIsValidTile = grid._isValidTile?.bind(tiles);
    grid._isValidTile = (coords: L.Coords) => {
      if (baseIsValidTile && !baseIsValidTile(coords)) return false;
      if (coords.z < 0) return false;
      const scale = 2 ** (activeRegion.maxZoom - coords.z);
      const maxTileX = Math.ceil(activeRegion.width / (256 * scale)) - 1;
      const maxTileY = Math.ceil(activeRegion.height / (256 * scale)) - 1;
      return (
        coords.x >= 0 &&
        coords.y >= 0 &&
        coords.x <= maxTileX &&
        coords.y <= maxTileY
      );
    };
    tiles.addTo(map);
    tileRef.current = tiles;
  }, [activeRegion?.region, activeRegion?.tilesPath]);

  const state: TrackState =
    status === "open" ? payload?.state ?? "SEARCHING" : "DISCONNECTED";
  const confidence = payload?.confidence ?? 0;
  const percent = Math.round(Math.min(1, Math.max(0, confidence)) * 100);
  const world = payload?.world ?? null;
  const modifier = state.toLowerCase().replaceAll("_", "-");
  const dotOffsets = useMemo(() => loadAllDotOffsets(), [activeRegion?.region]);

  // Live pin + camera follow. A manual pan/zoom pauses following until
  // FOLLOW_RESUME_MS passes or the user presses the follow button.
  useEffect(() => {
    const map = mapRef.current;
    if (!map || activeRegion === null) return;
    if (position === null) {
      liveRef.current?.remove();
      liveRef.current = null;
      return;
    }
    const offset = dotOffsets[activeRegion.region] ?? { x: 0, y: 0 };
    const point = toLatLng(position.x + offset.x, position.y + offset.y);
    if (liveRef.current === null) {
      liveRef.current = L.marker(point, {
        icon: miniPin(state),
        interactive: false,
        zIndexOffset: 1000,
        keyboard: false,
      }).addTo(map);
    } else {
      liveRef.current.setLatLng(point);
      liveRef.current.setIcon(miniPin(state));
    }
    if (!manualRef.current) {
      map.invalidateSize();
      map.setView(point, followZoom(activeRegion.maxZoom, map.getSize()), {
        animate: false,
      });
      setZoomLevel(map.getZoom());
    }
  }, [position?.x, position?.y, state, activeRegion?.region, activeRegion?.maxZoom]);

  // Draw the real marker icons near the viewport. Priority (waypoints, chests,
  // bosses first) keeps the capped set useful, and collected marks stay dimmed.
  const syncVisibleMarkers = useCallback(() => {
    const map = mapRef.current;
    const layer = nearRef.current;
    if (!map || !layer || activeRegionRef.current === null) return;
    // Viewport in chart pixels (CRS.Simple: latlng = (-y, x)), plus a margin.
    const view = map.getBounds();
    const bounds: ChartBounds = {
      minX: view.getWest(),
      maxX: view.getEast(),
      minY: -view.getNorth(),
      maxY: -view.getSouth(),
    };
    const markers = markersRef.current;
    const visible = markersInBounds(markers, bounds);
    const collectedNow = collectedRef.current;
    const key = boundsKey(activeRegionRef.current.region, bounds, visible.length, collectedNow);
    if (key === lastNearKey.current) return;
    lastNearKey.current = key;
    layer.clearLayers();
    spritesRef.current.clear();
    const renderer = rendererRef.current;
    if (!renderer) return;
    for (const marker of visible) {
      const spriteMarker = new SpriteMarker(toLatLng(marker.x, marker.y), {
        renderer,
        radius: 10,
        weight: 0,
        fillOpacity: 0,
        opacity: 0,
        interactive: false,
      });
      const paint = () => {
        const sprites = getMarkerSprites(marker, onSpriteLoad);
        const isCollected = collectedRef.current.has(marker.id);
        const size = markerIconSize(map.getZoom(), map.getMaxZoom());
        // Use the real marker icon in both states; found marks are dimmed
        // and get the same mint check badge as on the main map.
        spriteMarker.setSprite(sprites.normal, size, isCollected);
      };
      const onSpriteLoad = () => {
        // An icon may finish loading after the chart switched; only redraw
        // markers that are still attached to a live map.
        if (!(spriteMarker as unknown as { _map?: L.Map | null })._map) return;
        paint();
      };
      paint();
      spriteMarker.addTo(layer);
      spritesRef.current.set(marker.id, spriteMarker);
    }
  }, []);

  // Redraw when the viewport moves/zooms or the chart's marker list changes.
  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    syncVisibleMarkers();
    map.on("moveend zoomend", syncVisibleMarkers);
    return () => {
      map.off("moveend zoomend", syncVisibleMarkers);
    };
  }, [syncVisibleMarkers, activeRegion?.region, activeMarkers, collected]);

  // Waypoint pins stay visible even when zoomed out, like the main map.
  const overviewCount = useMemo(
    () => activeMarkers.filter(isOverviewMarker).length,
    [activeMarkers],
  );

  const moveDrag = useWindowDrag("move");
  const cornerDrag = useWindowDrag("resize");

  return (
    <div className={`overlay-map overlay-map--${modifier}`}>
      <div className="overlay-map__frame" aria-hidden="true" />
      {(["top", "right", "bottom", "left"] as const).map((side) => (
        <div
          key={side}
          className={`overlay-map__edge overlay-map__edge--${side}`}
          title="Drag to move the mini-map"
          {...moveDrag}
        />
      ))}
      <span
        className="overlay-map__resize"
        title="Drag to resize the mini-map"
        {...cornerDrag}
      />
      <div className="overlay-map__viewport" ref={containerRef} />
      <div className="overlay-map__head">
        <span className="overlay-map__dot" aria-hidden="true" />
        <span className="overlay-map__state">{stateLabel(state)}</span>
        <span className="overlay-map__chart">{activeRegion?.label ?? "Chart"}</span>
        <span className="overlay-map__link">{CONNECTION_COPY[status]}</span>
      </div>
      <div className="overlay-map__tools" role="group" aria-label="Mini-map controls">
        <button
          type="button"
          onClick={() => mapRef.current?.zoomIn(0.5)}
          aria-label="Zoom in"
          title="Zoom in"
        >
          +
        </button>
        <button
          type="button"
          onClick={() => mapRef.current?.zoomOut(0.5)}
          aria-label="Zoom out"
          title="Zoom out"
        >
          −
        </button>
        <button
          type="button"
          className={manual ? "is-manual" : "is-following"}
          onClick={followPlayer}
          aria-label="Follow the player again"
          title={manual ? "Resume following the player" : "Following the player"}
        >
          {manual ? "Follow" : "Following"}
        </button>
        <span className="overlay-map__count" title="Markers on this chart">
          {overviewCount}/{activeMarkers.length}
        </span>
      </div>
      <div className="overlay-map__coords">
        <span>
          <em>X</em>
          {roundCoord(world?.x)}
        </span>
        <span>
          <em>Y</em>
          {roundCoord(world?.y)}
        </span>
        <span className="overlay-map__conf" title={`Map zoom ${zoomLevel.toFixed(2)}`}>
          {percent}%
        </span>
      </div>
    </div>
  );
}
