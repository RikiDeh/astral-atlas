import { useCallback, useEffect, useRef, useState } from "react";
import L from "leaflet";
import { toLatLng } from "../lib/mapCoords";
import { getCategorySprites, type SpriteSet } from "../lib/markerSprites";
import type { MapMarker, TrackState } from "../lib/types";

const MAX_VISIBLE_MARKERS = 700;
const CATEGORY_PRIORITY: Record<string, number> = {
  Waypoint: 0,
  Chest: 1,
  Echo: 2,
  Puzzle: 3,
  Quest: 4,
  Resource: 5,
  Other: 6,
};

class SpriteCircleMarker extends L.CircleMarker {
  sprite: HTMLImageElement | null = null;
  spriteSize = 24;

  setSprite(sprite: HTMLImageElement, size: number) {
    this.sprite = sprite;
    this.spriteSize = size;
    this.redraw();
  }

  _updatePath() {
    const renderer = (this as unknown as { _renderer?: L.Canvas & { _ctx?: CanvasRenderingContext2D } })._renderer;
    const point = (this as unknown as { _point?: L.Point })._point;
    const ctx = renderer?._ctx;
    if (ctx && point && this.sprite && this.sprite.complete && this.sprite.naturalWidth > 0) {
      const half = this.spriteSize / 2;
      ctx.drawImage(this.sprite, point.x - half, point.y - half, this.spriteSize, this.spriteSize);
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
  onTileError: () => void;
}

function liveIcon(state: TrackState): L.DivIcon {
  const modifier = state.toLowerCase().replaceAll("_", "-");
  return L.divIcon({
    className: "live-marker-shell",
    html: `
      <div class="live-pin live-pin--${modifier}">
        <span class="live-pin__halo"></span>
        <span class="live-pin__ring"></span>
        <span class="live-pin__core"></span>
        <span class="live-pin__arrow"></span>
      </div>`,
    iconSize: [80, 80],
    iconAnchor: [40, 40],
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
  onTileError,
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
  const onSelectRef = useRef(onSelectMarker);
  const onTileErrorRef = useRef(onTileError);
  const markerRefsRef = useRef<Map<string, SpriteCircleMarker>>(new Map());
  const markerCategoryRef = useRef<Map<string, string>>(new Map());
  const rendererRef = useRef<L.Canvas | null>(null);
  const [mapVersion, setMapVersion] = useState(0);

  // Latest-value refs let the per-marker style updates avoid rebuilding 8k+
  // canvas layers whenever the log or selection changes.
  const collectedRef = useRef(collected);
  collectedRef.current = collected;
  const selectedRef = useRef(selectedId);
  selectedRef.current = selectedId;
  const markersRef = useRef(markers);
  markersRef.current = markers;

  const applyMarkerSprite = useCallback((marker: SpriteCircleMarker, id: string, category: string) => {
    const sprites: SpriteSet = getCategorySprites(category, () => {
      for (const item of markerRefsRef.current.values()) item.redraw();
    });
    if (selectedRef.current === id) {
      marker.setRadius(14);
      marker.setSprite(sprites.selected, 28);
    } else if (collectedRef.current.has(id)) {
      marker.setRadius(9);
      marker.setSprite(sprites.collected, 18);
    } else {
      marker.setRadius(12);
      marker.setSprite(sprites.normal, 24);
    }
  }, []);

  useEffect(() => {
    onManualPanRef.current = onManualPan;
    onSelectRef.current = onSelectMarker;
    onTileErrorRef.current = onTileError;
  }, [onManualPan, onSelectMarker, onTileError]);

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
    tiles.on("tileerror", () => {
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
      observer.disconnect();
      if (animationRef.current !== null) {
        cancelAnimationFrame(animationRef.current);
      }
      if (readoutFrame !== null) {
        cancelAnimationFrame(readoutFrame);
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

    const target = L.latLng(toLatLng(position.x, position.y));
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
    const duration = 260;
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
      duration: 0.45,
      easeLinearity: 0.25,
    });
  }, [follow, position?.x, position?.y, mapVersion]);

  const syncVisibleMarkers = useCallback(() => {
    const map = mapRef.current;
    const layer = markerLayerRef.current;
    if (!map || !layer) return;

    const zoom = map.getZoom();
    const viewBounds = map.getBounds().pad(0.25);
    const waypointsOnly = zoom < 2.75;

    const candidates: MapMarker[] = [];
    for (const item of markersRef.current) {
      const isSelected = selectedRef.current === item.id;
      if (waypointsOnly && item.category !== "Waypoint" && !isSelected) continue;
      const ll = toLatLng(item.x, item.y);
      if (isSelected || viewBounds.contains(ll)) {
        candidates.push(item);
      }
    }

    if (candidates.length > MAX_VISIBLE_MARKERS) {
      candidates.sort((a, b) => {
        if (a.id === selectedRef.current) return -1;
        if (b.id === selectedRef.current) return 1;
        return (CATEGORY_PRIORITY[a.category] ?? 9) - (CATEGORY_PRIORITY[b.category] ?? 9);
      });
      candidates.length = MAX_VISIBLE_MARKERS;
    }

    layer.clearLayers();
    markerRefsRef.current.clear();
    markerCategoryRef.current.clear();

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
      applyMarkerSprite(marker, item.id, item.category);
    }
  }, [applyMarkerSprite]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map) return;
    syncVisibleMarkers();
    const onMove = () => syncVisibleMarkers();
    map.on("moveend zoomend", onMove);
    return () => {
      map.off("moveend zoomend", onMove);
    };
  }, [markers, mapVersion, syncVisibleMarkers]);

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

  return (
    <div className="map-stage">
      <div ref={containerRef} className="map-canvas" aria-label="Interactive world map" />
      <div ref={readoutRef} className="map-readout" aria-hidden="true">
        E —  ·  S —
      </div>
      <div className="map-controls hud-interactive">
        <button type="button" onClick={zoomIn} aria-label="Zoom in">
          <span aria-hidden="true">+</span>
        </button>
        <button type="button" onClick={zoomOut} aria-label="Zoom out">
          <span aria-hidden="true">−</span>
        </button>
        <button
          type="button"
          onClick={resetView}
          aria-label="Reset map view"
          className="map-controls__reset"
        >
          <svg viewBox="0 0 24 24" aria-hidden="true">
            <path d="M4 9V4h5M20 15v5h-5M20 9V4h-5M4 15v5h5" />
          </svg>
        </button>
      </div>
    </div>
  );
}
