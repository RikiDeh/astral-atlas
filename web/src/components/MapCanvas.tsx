import { useCallback, useEffect, useRef, useState } from "react";
import L from "leaflet";
import { toLatLng } from "../lib/mapCoords";
import { drawFoundBadge, getMarkerSprites, type SpriteSet } from "../lib/markerSprites";
import type { MapMarker, TrackState } from "../lib/types";

const MAX_VISIBLE_MARKERS = 700;
const CATEGORY_PRIORITY: Record<string, number> = {
  Waypoint: 0,
  Featured: 0,
  Chest: 1,
  Battle: 1,
  Echo: 2,
  "Ascension Material": 2,
  Puzzle: 3,
  Mineral: 3,
  Quest: 4,
  Monster: 4,
  Resource: 5,
  Others: 5,
  Other: 6,
};

function isOverviewMarker(marker: MapMarker): boolean {
  if (marker.category === "Waypoint") return true;
  return (
    marker.type === "z1" ||
    marker.type === "z2" ||
    marker.type === "z3"
  );
}

const TYPE_PRIORITY: Record<string, number> = {
  z1: 0,
  z2: 1,
  z3: 2,
  z7: 3,
};

class SpriteCircleMarker extends L.CircleMarker {
  sprite: HTMLImageElement | null = null;
  spriteSize = 24;
  spriteFound = false;

  setSprite(sprite: HTMLImageElement, size: number, found = false) {
    this.sprite = sprite;
    this.spriteSize = size;
    this.spriteFound = found;
    this.redraw();
  }

  _updatePath() {
    const renderer = (this as unknown as { _renderer?: L.Canvas & { _ctx?: CanvasRenderingContext2D } })._renderer;
    const point = (this as unknown as { _point?: L.Point })._point;
    const ctx = renderer?._ctx;
    if (ctx && point && this.sprite && this.sprite.complete && this.sprite.naturalWidth > 0) {
      // appsample pins anchor bottom-centre (iconSize 28x28, anchor [14,28]);
      // draw the sprite so its tip sits on the map coordinate.
      const half = this.spriteSize / 2;
      ctx.save();
      if (this.spriteFound) ctx.globalAlpha *= 0.42;
      ctx.drawImage(this.sprite, point.x - half, point.y - this.spriteSize, this.spriteSize, this.spriteSize);
      ctx.restore();
      if (this.spriteFound) {
        drawFoundBadge(
          ctx,
          point.x + half - this.spriteSize * 0.14,
          point.y - this.spriteSize + this.spriteSize * 0.12,
          Math.max(10, this.spriteSize * 0.46),
        );
      }
      return;
    }
    const proto = L.CircleMarker.prototype as unknown as { _updatePath?: () => void };
    proto._updatePath?.call(this);
  }
}

export interface MapFocus {
  x: number;
  y: number;
  seq: number;
}

interface MapCanvasProps {
  width: number;
  height: number;
  maxZoom: number;
  tilesPath: string;
  follow: boolean;
  focus: MapFocus | null;
  position: { x: number; y: number } | null;
  state: TrackState;
  markers: MapMarker[];
  collected: Set<string>;
  selectedId: string | null;
  onSelectMarker: (id: string | null) => void;
  onManualPan: () => void;
  onEnableFollow: () => void;
  /** False when there is no fix to center on (nor another chart to jump to). */
  locatable?: boolean;
  onTileError: () => void;
  /** Map-pixel correction per map, applied to the live dot. */
  dotOffsets: Record<string, { x: number; y: number }>;
  activeMapId: string | null;
  /** Shift the active map's dot offset by ``dx``/``dy`` map pixels. */
  onNudgeDot: (dx: number, dy: number) => void;
  onResetDot: () => void;
}

function liveIcon(state: TrackState): L.DivIcon {
  const modifier = state.toLowerCase().replaceAll("_", "-");
  return L.divIcon({
    className: "live-marker-shell",
    html: `
      <div class="live-pin live-pin--${modifier}">
        <span class="live-pin__pulse"></span>
        <span class="live-pin__reticle"></span>
        <span class="live-pin__bead"></span>
      </div>`,
    iconSize: [64, 64],
    iconAnchor: [32, 32],
  });
}

export function MapCanvas({
  width,
  height,
  maxZoom,
  tilesPath,
  follow,
  focus,
  position,
  state,
  markers,
  collected,
  selectedId,
  onSelectMarker,
  onManualPan,
  onEnableFollow,
  locatable = true,
  onTileError,
  dotOffsets,
  activeMapId,
  onNudgeDot,
  onResetDot,
}: MapCanvasProps) {
  const containerRef = useRef<HTMLDivElement | null>(null);
  const readoutRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const initialViewRef = useRef<{
    center: L.LatLng;
    zoom: number;
    narrow: boolean;
  } | null>(null);
  const liveMarkerRef = useRef<L.Marker | null>(null);
  const markerLayerRef = useRef<L.LayerGroup | null>(null);
  const animationRef = useRef<number | null>(null);
  const hasFollowedRef = useRef(false);
  const onManualPanRef = useRef(onManualPan);
  const onEnableFollowRef = useRef(onEnableFollow);
  const onSelectRef = useRef(onSelectMarker);
  const onTileErrorRef = useRef(onTileError);
  const markerRefsRef = useRef<Map<string, SpriteCircleMarker>>(new Map());
  const markerCategoryRef = useRef<Map<string, string>>(new Map());
  const markerMetaRef = useRef<
    Map<string, { type?: string; icon?: string; category: string }>
  >(new Map());
  const rendererRef = useRef<L.Canvas | null>(null);
  const compactMarkersRef = useRef(false);
  const refreshFrameRef = useRef<number | null>(null);
  const applyMarkerSpriteRef = useRef<
    (marker: SpriteCircleMarker, id: string, category: string) => void
  >(() => {});
  const [mapVersion, setMapVersion] = useState(0);

  // Latest-value refs let the per-marker style updates avoid rebuilding 8k+
  // canvas layers whenever the log or selection changes.
  const collectedRef = useRef(collected);
  collectedRef.current = collected;
  const selectedRef = useRef(selectedId);
  selectedRef.current = selectedId;
  const markersRef = useRef(markers);
  markersRef.current = markers;
  // The dot offset nudges from the UI; keep the latest without remounting.
  const dotOffsetRef = useRef<{ x: number; y: number }>({ x: 0, y: 0 });
  dotOffsetRef.current = activeMapId
    ? dotOffsets[activeMapId] ?? { x: 0, y: 0 }
    : { x: 0, y: 0 };
  const positionRef = useRef(position);
  positionRef.current = position;

  const applyMarkerSprite = useCallback((marker: SpriteCircleMarker, id: string, category: string) => {
    const meta = markerMetaRef.current.get(id) ?? { category };
    const sprites: SpriteSet = getMarkerSprites(meta, () => {
      // An icon finished loading: re-apply the sprites once on the next frame
      // so markers still showing the placeholder switch to the real icon.
      if (refreshFrameRef.current !== null) return;
      refreshFrameRef.current = requestAnimationFrame(() => {
        refreshFrameRef.current = null;
        for (const [otherId, item] of markerRefsRef.current.entries()) {
          const otherMeta = markerMetaRef.current.get(otherId);
          if (otherMeta) {
            applyMarkerSpriteRef.current(item, otherId, otherMeta.category);
          }
        }
      });
    });
    const compact = compactMarkersRef.current;
    const found = collectedRef.current.has(id);
    if (selectedRef.current === id) {
      marker.setRadius(16);
      marker.setSprite(sprites.selected, 34, found);
    } else if (found) {
      marker.setRadius(compact ? 6 : 9);
      marker.setSprite(sprites.normal, compact ? 16 : 24, true);
    } else {
      marker.setRadius(compact ? 8 : 13);
      marker.setSprite(sprites.normal, compact ? 18 : 28);
    }
  }, []);
  applyMarkerSpriteRef.current = applyMarkerSprite;

  useEffect(() => {
    onManualPanRef.current = onManualPan;
    onEnableFollowRef.current = onEnableFollow;
    onSelectRef.current = onSelectMarker;
    onTileErrorRef.current = onTileError;
  }, [onManualPan, onEnableFollow, onSelectMarker, onTileError]);

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    // Pyramid convention: z=maxZoom is native resolution, z0 is the whole map.
    // Scaling CRS.Simple by 1/2^maxZoom aligns tile z with map zoom.
    const crs = L.extend({}, L.CRS.Simple, {
      transformation: new L.Transformation(1 / 2 ** maxZoom, 0, -1 / 2 ** maxZoom, 0),
    }) as L.CRS;

    const map = L.map(container, {
      crs,
      minZoom: 0,
      maxZoom,
      zoomControl: false,
      attributionControl: false,
      zoomSnap: 0.25,
      zoomDelta: 0.5,
      wheelPxPerZoomLevel: 90,
      maxBoundsViscosity: 0.75,
    });
    mapRef.current = map;

    const bounds = L.latLngBounds([
      [-height, 0],
      [0, width],
    ]);

    let disposed = false;
    let tileErrors = 0;
    const tiles = L.tileLayer(tilesPath, {
      tileSize: 256,
      minZoom: 0,
      maxZoom,
      maxNativeZoom: maxZoom,
      noWrap: true,
      tms: false,
      bounds,
      keepBuffer: 3,
      updateWhenIdle: false,
    });
    // The pyramid only contains tiles that overlap the image rectangle. At
    // low zoom the grid is fractional (e.g. 19456px / 8192px = 2.375 tiles), so
    // Leaflet's generic bounds overlap check still asks for a phantom edge
    // row/column that was never generated. Reject those before a request is
    // made instead of treating the resulting error as a missing pyramid.
    type TileGrid = L.GridLayer & { _isValidTile?: (coords: L.Coords) => boolean };
    const grid = tiles as TileGrid;
    const baseIsValidTile = grid._isValidTile?.bind(tiles);
    grid._isValidTile = (coords: L.Coords) => {
      if (baseIsValidTile && !baseIsValidTile(coords)) return false;
      if (coords.z < 0) return false;
      const scale = 2 ** (maxZoom - coords.z);
      const maxTileX = Math.ceil(width / (256 * scale)) - 1;
      const maxTileY = Math.ceil(height / (256 * scale)) - 1;
      return (
        coords.x >= 0 &&
        coords.y >= 0 &&
        coords.x <= maxTileX &&
        coords.y <= maxTileY
      );
    };
    tiles.on("tileerror", () => {
      // Tiles aborted while swapping maps are not a missing-pyramid signal.
      if (disposed) return;
      tileErrors += 1;
      if (tileErrors === 3) onTileErrorRef.current();
    });
    tiles.addTo(map);

    // Phones get a usable close-up instead of the whole chart squeezed into a
    // narrow portrait viewport; desktop fits the complete map.
    const narrow = container.clientWidth > 0 && container.clientWidth < 640;
    const initialZoom = narrow ? Math.max(0, maxZoom - 0.4) : 0;
    const initialCenter = L.latLng(-height / 2, width / 2);
    initialViewRef.current = { center: initialCenter, zoom: initialZoom, narrow };
    if (narrow) {
      map.setView(initialCenter, initialZoom);
    } else {
      map.fitBounds(bounds, { padding: [48, 48], animate: false });
    }
    map.setMaxBounds(bounds.pad(0.5));
    map.on("dragstart", () => onManualPanRef.current());
    map.on("click", () => onSelectRef.current(null));

    let readoutFrame: number | null = null;
    let pendingPoint: L.LatLng | null = null;
    const drawReadout = () => {
      readoutFrame = null;
      const node = readoutRef.current;
      if (!node) return;
      if (pendingPoint === null) {
        node.textContent = "E —  ·  S —";
        return;
      }
      const projected = map.project(pendingPoint, maxZoom);
      node.textContent = `E ${Math.round(projected.x)}  ·  S ${Math.round(-projected.y)}`;
    };
    map.on("mousemove", (event: L.LeafletMouseEvent) => {
      pendingPoint = event.latlng;
      if (readoutFrame === null) {
        readoutFrame = requestAnimationFrame(drawReadout);
      }
    });
    map.on("mouseout", () => {
      pendingPoint = null;
      if (readoutFrame === null) {
        readoutFrame = requestAnimationFrame(drawReadout);
      }
    });

    const layer = L.layerGroup().addTo(map);
    markerLayerRef.current = layer;
    rendererRef.current = L.canvas({ padding: 0.5 });

    const observer = new ResizeObserver(() => {
      map.invalidateSize({ pan: false });
    });
    observer.observe(container);
    setMapVersion((version) => version + 1);

    return () => {
      disposed = true;
      observer.disconnect();
      if (animationRef.current !== null) {
        cancelAnimationFrame(animationRef.current);
      }
      if (readoutFrame !== null) {
        cancelAnimationFrame(readoutFrame);
      }
      if (refreshFrameRef.current !== null) {
        cancelAnimationFrame(refreshFrameRef.current);
        refreshFrameRef.current = null;
      }
      liveMarkerRef.current = null;
      markerLayerRef.current = null;
      markerRefsRef.current.clear();
      markerCategoryRef.current.clear();
      rendererRef.current = null;
      initialViewRef.current = null;
      hasFollowedRef.current = false;
      map.remove();
      mapRef.current = null;
    };
  }, [width, height, maxZoom, tilesPath]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;

    if (position === null) {
      liveMarkerRef.current?.remove();
      liveMarkerRef.current = null;
      return;
    }

    const offset = dotOffsetRef.current;
    const target = L.latLng(
      toLatLng(position.x + offset.x, position.y + offset.y),
    );
    let marker = liveMarkerRef.current;
    if (marker === null) {
      marker = L.marker(target, {
        icon: liveIcon(state),
        interactive: false,
        zIndexOffset: 2000,
        keyboard: false,
      }).addTo(map);
      liveMarkerRef.current = marker;
      return;
    }

    const from = marker.getLatLng();
    const distance = from.distanceTo(target);
    if (distance > 700) {
      marker.setLatLng(target);
      return;
    }

    if (animationRef.current !== null) cancelAnimationFrame(animationRef.current);
    const started = performance.now();
    // Fixes arrive at ~2 fps; a long animation spends most of its time
    // catching up and makes the dot trail the player by several metres.
    const duration = 130;
    const step = (now: number) => {
      const t = Math.min(1, (now - started) / duration);
      const eased = 1 - (1 - t) ** 3;
      marker?.setLatLng(
        L.latLng(
          from.lat + (target.lat - from.lat) * eased,
          from.lng + (target.lng - from.lng) * eased,
        ),
      );
      if (t < 1) animationRef.current = requestAnimationFrame(step);
    };
    animationRef.current = requestAnimationFrame(step);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [position?.x, position?.y, mapVersion]);

  // A nudge only shifts the dot, so move the marker without re-running the
  // whole position effect (which would treat it as a jump).
  useEffect(() => {
    const marker = liveMarkerRef.current;
    const current = positionRef.current;
    if (!marker || !current) return;
    const offset = activeMapId
      ? dotOffsets[activeMapId] ?? { x: 0, y: 0 }
      : { x: 0, y: 0 };
    marker.setLatLng(toLatLng(current.x + offset.x, current.y + offset.y));
  }, [dotOffsets, activeMapId]);

  useEffect(() => {
    const marker = liveMarkerRef.current;
    if (marker) marker.setIcon(liveIcon(state));
  }, [state]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || focus === null) return;
    const zoom = Math.max(0, maxZoom - 2);
    const size = map.getSize();
    // Tile zoom z maps the native image by 2^(z - maxZoom); keep the viewport
    // inside the chart so focusing an edge marker never reveals empty canvas.
    const scale = 2 ** (zoom - maxZoom);
    const viewWidth = size.x / scale;
    const viewHeight = size.y / scale;
    let centreX = focus.x;
    let centreY = focus.y;
    if (viewWidth < width) {
      centreX = Math.min(Math.max(centreX, viewWidth / 2), width - viewWidth / 2);
    } else {
      centreX = width / 2;
    }
    if (viewHeight < height) {
      centreY = Math.min(Math.max(centreY, viewHeight / 2), height - viewHeight / 2);
    } else {
      centreY = height / 2;
    }
    map.flyTo(toLatLng(centreX, centreY), zoom, {
      animate: true,
      duration: 0.7,
    });
  }, [focus, maxZoom, mapVersion, width, height]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || !follow || position === null) return;
    const target = toLatLng(position.x, position.y);
    if (!hasFollowedRef.current) {
      // The first fix jumps instead of animating: the initial ResizeObserver
      // can interrupt a pan and leave the pin visibly off-centre.
      hasFollowedRef.current = true;
      map.setView(target, map.getZoom(), { animate: false });
      return;
    }
    map.panTo(target, {
      animate: true,
      duration: 0.25,
      easeLinearity: 0.25,
    });
  }, [follow, position?.x, position?.y, mapVersion]);

  const syncVisibleMarkers = useCallback(() => {
    const map = mapRef.current;
    const layer = markerLayerRef.current;
    if (!map || !layer) return;

    const zoom = map.getZoom();
    const viewBounds = map.getBounds().pad(0.25);
    // Scale the overview detail threshold with the map's native zoom so big
    // combined maps (Huanglong, Rinascita) stay readable at fit zoom instead
    // of dumping hundreds of overlapping icons on the coastline.
    const waypointsOnly = zoom < Math.max(2.0, maxZoom - 3.25);
    compactMarkersRef.current =
      markersRef.current.length > 5000 && zoom < maxZoom - 2.5;

    const candidates: MapMarker[] = [];
    for (const item of markersRef.current) {
      const isSelected = selectedRef.current === item.id;
      if (waypointsOnly && !isOverviewMarker(item) && !isSelected) continue;
      const ll = toLatLng(item.x, item.y);
      if (isSelected || viewBounds.contains(ll)) {
        candidates.push(item);
      }
    }

    if (candidates.length > MAX_VISIBLE_MARKERS) {
      candidates.sort((a, b) => {
        if (a.id === selectedRef.current) return -1;
        if (b.id === selectedRef.current) return 1;
        const category =
          (CATEGORY_PRIORITY[a.category] ?? 9) -
          (CATEGORY_PRIORITY[b.category] ?? 9);
        if (category !== 0) return category;
        const typeA = TYPE_PRIORITY[a.type ?? ""] ?? 5;
        const typeB = TYPE_PRIORITY[b.type ?? ""] ?? 5;
        if (typeA !== typeB) return typeA - typeB;
        return (a.type ?? "").localeCompare(b.type ?? "");
      });
      candidates.length = MAX_VISIBLE_MARKERS;
    }

    layer.clearLayers();
    markerRefsRef.current.clear();
    markerCategoryRef.current.clear();
    markerMetaRef.current.clear();
    markerMetaRef.current.clear();

    const renderer = rendererRef.current ?? undefined;
    for (const item of candidates) {
      const marker = new SpriteCircleMarker(toLatLng(item.x, item.y), {
        renderer,
        radius: 12,
        weight: 0,
        fillOpacity: 0,
        opacity: 0,
        bubblingMouseEvents: false,
      });
      marker.on("click", () => onSelectRef.current(item.id));
      marker.addTo(layer);
      markerRefsRef.current.set(item.id, marker);
      markerCategoryRef.current.set(item.id, item.category);
      markerMetaRef.current.set(item.id, {
        type: item.type,
        icon: item.icon,
        category: item.category,
      });
      applyMarkerSprite(marker, item.id, item.category);
    }
  }, [applyMarkerSprite, maxZoom]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    syncVisibleMarkers();
    const onMove = () => syncVisibleMarkers();
    map.on("moveend zoomend", onMove);
    return () => {
      map.off("moveend zoomend", onMove);
    };
  }, [markers, mapVersion, maxZoom, syncVisibleMarkers]);

  useEffect(() => {
    for (const [id, marker] of markerRefsRef.current.entries()) {
      const cat = markerCategoryRef.current.get(id) ?? "Other";
      applyMarkerSprite(marker, id, cat);
    }
  }, [collected, selectedId, applyMarkerSprite]);

  const zoomIn = () => mapRef.current?.zoomIn(0.5);
  const zoomOut = () => mapRef.current?.zoomOut(0.5);
  const resetView = () => {
    const map = mapRef.current;
    const view = initialViewRef.current;
    if (!map || !view) return;
    if (view.narrow) {
      map.setView(view.center, view.zoom, { animate: true });
    } else {
      map.fitBounds(
        L.latLngBounds([
          [-height, 0],
          [0, width],
        ]),
        { padding: [48, 48] },
      );
    }
  };
  const locatePlayer = () => {
    // Enable following first: when the player is on another chart this
    // switches maps and the remounted canvas centres on the fresh fix.
    onEnableFollowRef.current();
    const map = mapRef.current;
    if (!map || position === null) return;
    const target = toLatLng(position.x, position.y);
    const zoom = Math.max(map.getZoom(), Math.max(0, maxZoom - 2));
    hasFollowedRef.current = true;
    map.setView(target, zoom, { animate: true });
  };

  return (
    <div className="map-stage">
      <div ref={containerRef} className="map-canvas" aria-label="Interactive world map" />
      <div ref={readoutRef} className="map-readout" aria-hidden="true">
        E —  ·  S —
      </div>
      <div className="map-controls hud-interactive" role="group" aria-label="Map controls">
        <div className="map-controls__zoom" role="group" aria-label="Zoom">
          <button type="button" onClick={zoomIn} aria-label="Zoom in" title="Zoom in">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M12 5v14M5 12h14" />
            </svg>
          </button>
          <button type="button" onClick={zoomOut} aria-label="Zoom out" title="Zoom out">
            <svg viewBox="0 0 24 24" aria-hidden="true">
              <path d="M5 12h14" />
            </svg>
          </button>
        </div>
        <span className="map-controls__divider" aria-hidden="true" />
        <button
          type="button"
          onClick={resetView}
          aria-label="Fit whole map in view"
          title="Fit whole map in view"
          className="map-controls__action"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M4 9V4h5M20 15v5h-5M20 9V4h-5M4 15v5h5" />
          </svg>
          <span>Fit map</span>
        </button>
        <button
          type="button"
          onClick={locatePlayer}
          disabled={!locatable}
          aria-label={
            position === null
              ? locatable
                ? "Switch to the player's chart"
                : "Center on player (no fix yet)"
              : "Center map on player"
          }
          title={
            position === null
              ? locatable
                ? "Switch to the chart the player is on"
                : "Waiting for a position fix"
              : "Center the map on your position"
          }
          className={`map-controls__action map-controls__locate ${
            follow && position !== null ? "is-on" : ""
          }`}
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <circle cx="12" cy="12" r="5" />
            <path d="M12 2.5v4M12 17.5v4M2.5 12h4M17.5 12h4" />
            <circle cx="12" cy="12" r="1.4" className="map-controls__core" />
          </svg>
          <span>
            {follow && position !== null
              ? "Following"
              : position === null && locatable
                ? "Find player"
                : "Center me"}
          </span>
        </button>
        <span className="map-controls__divider" aria-hidden="true" />
        <div
          className="map-controls__nudge"
          role="group"
          aria-label="Fine-tune the live dot"
          title="Shift the live dot if it does not sit on your character (saved per map)"
        >
          <span className="map-controls__nudge-label">Dot</span>
          <button type="button" onClick={() => onNudgeDot(0, -8)} aria-label="Nudge dot up" title="Nudge dot up">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 14 6-6 6 6" /></svg>
          </button>
          <button type="button" onClick={() => onNudgeDot(0, 8)} aria-label="Nudge dot down" title="Nudge dot down">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m6 10 6 6 6-6" /></svg>
          </button>
          <button type="button" onClick={() => onNudgeDot(-8, 0)} aria-label="Nudge dot left" title="Nudge dot left">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m14 6-6 6 6 6" /></svg>
          </button>
          <button type="button" onClick={() => onNudgeDot(8, 0)} aria-label="Nudge dot right" title="Nudge dot right">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="m10 6 6 6-6 6" /></svg>
          </button>
          <button type="button" onClick={onResetDot} aria-label="Reset dot offset" title="Reset dot offset for this map">
            <svg viewBox="0 0 24 24" aria-hidden="true"><path d="M5 12a7 7 0 1 0 2.4-5.3M5 4.5V9h4.5" /></svg>
          </button>
        </div>
      </div>
    </div>
  );
}
