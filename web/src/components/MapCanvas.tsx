import { useEffect, useRef, useState } from "react";
import L from "leaflet";
import { categoryColor, toLatLng } from "../lib/mapCoords";
import type { MapMarker, TrackState } from "../lib/types";

export interface MapFocus {
  x: number;
  y: number;
  seq: number;
}

interface MapCanvasProps {
  width: number;
  height: number;
  maxZoom: number;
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

function escapeHtml(value: string): string {
  return value.replace(
    /[&<>"']/g,
    (character) =>
      ({
        "&": "&amp;",
        "<": "&lt;",
        ">": "&gt;",
        '"': "&quot;",
        "'": "&#39;",
      })[character] ?? character,
  );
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
  const [mapVersion, setMapVersion] = useState(0);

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
    const tiles = L.tileLayer("/tiles/{z}/{x}/{y}.png", {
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
      initialViewRef.current = null;
      hasFollowedRef.current = false;
      map.remove();
      mapRef.current = null;
    };
  }, [width, height, maxZoom]);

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
  }, [position?.x, position?.y]);

  useEffect(() => {
    const marker = liveMarkerRef.current;
    if (marker) marker.setIcon(liveIcon(state));
  }, [state]);

  useEffect(() => {
    const map = mapRef.current;
    if (!map || focus === null) return;
    const zoom = maxZoom;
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
  }, [follow, position?.x, position?.y]);

  useEffect(() => {
    const layer = markerLayerRef.current;
    if (!layer) return;
    layer.clearLayers();

    for (const item of markers) {
      const color = categoryColor(item.category);
      const classes = [
        "map-marker",
        collected.has(item.id) ? "is-collected" : "",
        selectedId === item.id ? "is-selected" : "",
      ]
        .filter(Boolean)
        .join(" ");
      const icon = L.divIcon({
        className: "map-marker-shell",
        html: `
          <div class="${classes}" style="--marker-color:${color}">
            <span class="map-marker__diamond"></span>
            <span class="map-marker__dot"></span>
            <span class="map-marker__check">✓</span>
          </div>`,
        iconSize: [30, 30],
        iconAnchor: [15, 15],
      });
      const marker = L.marker(toLatLng(item.x, item.y), {
        icon,
        title: item.name,
        keyboard: true,
        bubblingMouseEvents: false,
        zIndexOffset: selectedId === item.id ? 800 : 0,
      });
      marker.bindTooltip(escapeHtml(item.name), {
        direction: "top",
        offset: [0, -12],
        className: "marker-tooltip",
        opacity: 1,
      });
      marker.on("click", () => onSelectRef.current(item.id));
      marker.addTo(layer);
    }
  }, [markers, collected, selectedId, mapVersion]);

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
