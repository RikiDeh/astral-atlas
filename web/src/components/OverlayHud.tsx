import { useEffect, useMemo, useRef, useState } from "react";
import L from "leaflet";
import { stateLabel } from "./StatusBadge";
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
import type {
  ConnectionStatus,
  MapRegion,
  TrackState,
} from "../lib/types";

const WS_STORAGE_KEY = "wuwa.wsUrl";
const MAP_STORAGE_KEY = "wuwa.activeMap";

/** How far around the player the mini-map keeps visible, in chart pixels. */
const MINI_VIEW_PIXELS = 2400;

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
 * It follows the player: the chart switches to whichever chart owns the live
 * fix, the view centres on the player and only a handful of nearby markers
 * are drawn. That keeps it cheap over the game while still answering "where
 * am I, what is near me" without alt-tabbing to the main window.
 */
export function OverlayHud() {
  const desktopPort = useDesktopPort();
  const wsUrl = useMemo(() => resolveOverlayWsUrl(desktopPort), [desktopPort]);
  const { payload, status } = useTrackerSocket(wsUrl);
  const [regions, setRegions] = useState<MapRegion[]>([]);
  const [regionId, setRegionId] = useState<string | null>(null);
  const [markersLoad, setMarkersLoad] = useState<{
    regionId: string | null;
    load: MarkersLoad;
  } | null>(null);
  const containerRef = useRef<HTMLDivElement | null>(null);
  const mapRef = useRef<L.Map | null>(null);
  const tileRef = useRef<L.TileLayer | null>(null);
  const liveRef = useRef<L.Marker | null>(null);
  const nearRef = useRef<L.LayerGroup | null>(null);
  const lastNearKey = useRef<string>("");
  const regionIdRef = useRef<string | null>(null);
  regionIdRef.current = regionId;

  const mapForSource = useMemo(() => buildMapForSource(regions), [regions]);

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

  // Create the Leaflet map once the container and a chart exist. Rebuild the
  // tile layer when the chart changes.
  useEffect(() => {
    if (!containerRef.current || activeRegion === null) return;
    // Same pyramid convention as the main MapCanvas: z=maxZoom is native
    // resolution and z=0 is the whole chart, so CRS.Simple is scaled by
    // 1/2^maxZoom to line map zoom up with tile zoom.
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
      scrollWheelZoom: false,
      boxZoom: false,
      keyboard: false,
      dragging: false,
      touchZoom: false,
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
    lastNearKey.current = "";
    // The overlay window can report its final size a frame after mount;
    // without this Leaflet keeps the initial size and centres off-screen.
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
      tileRef.current = null;
      map.remove();
      mapRef.current = null;
    };
  }, [activeRegion?.region]);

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

  const position =
    activeRegion === null ? null : matchOnMap(activeRegion, payload);
  const state: TrackState =
    status === "open" ? payload?.state ?? "SEARCHING" : "DISCONNECTED";
  const confidence = payload?.confidence ?? 0;
  const percent = Math.round(Math.min(1, Math.max(0, confidence)) * 100);
  const world = payload?.world ?? null;
  const modifier = state.toLowerCase().replaceAll("_", "-");
  const dotOffsets = useMemo(() => loadAllDotOffsets(), [activeRegion?.region]);

  // Live pin + camera follow. Zoom stays close enough to read the terrain
  // around the player; the chart itself is 4k-14k px wide.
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
    // Zoom so MINI_VIEW_PIXELS of chart fit the shorter side of the overlay.
    map.invalidateSize();
    const size = map.getSize();
    const side = Math.max(120, Math.min(size.x, size.y));
    const zoom = Math.max(
      0,
      Math.min(
        activeRegion.maxZoom,
        activeRegion.maxZoom + Math.log2(side / MINI_VIEW_PIXELS),
      ),
    );
    map.setView(point, zoom, { animate: false });
  }, [position?.x, position?.y, state, activeRegion?.region, activeRegion?.maxZoom]);

  // Draw only the markers near the player (within the view + margin). On a
  // 13k-marker chart this keeps the overlay to a few dozen canvas circles.
  useEffect(() => {
    const map = mapRef.current;
    const layer = nearRef.current;
    if (!map || !layer || activeRegion === null) return;
    if (position === null) {
      if (lastNearKey.current !== "") {
        layer.clearLayers();
        lastNearKey.current = "";
      }
      return;
    }
    const radius = MINI_VIEW_PIXELS * 1.4;
    const nearby = activeMarkers.filter(
      (marker) =>
        Math.abs(marker.x - position.x) <= radius &&
        Math.abs(marker.y - position.y) <= radius,
    );
    const key = `${activeRegion.region}:${Math.round(position.x / radius)}:${Math.round(position.y / radius)}:${nearby.length}`;
    if (key === lastNearKey.current) return;
    lastNearKey.current = key;
    layer.clearLayers();
    for (const marker of nearby.slice(0, 80)) {
      L.circleMarker(toLatLng(marker.x, marker.y), {
        radius: 3.5,
        color: "#041013",
        weight: 1,
        fillColor: "#c9a45c",
        fillOpacity: 0.95,
        interactive: false,
      }).addTo(layer);
    }
  }, [position?.x, position?.y, activeRegion?.region, activeMarkers]);

  return (
    <div className={`overlay-map overlay-map--${modifier}`}>
      <div className="overlay-map__viewport" ref={containerRef} />
      <div className="overlay-map__head">
        <span className="overlay-map__dot" aria-hidden="true" />
        <span className="overlay-map__state">{stateLabel(state)}</span>
        <span className="overlay-map__chart">{activeRegion?.label ?? "Chart"}</span>
        <span className="overlay-map__link">{CONNECTION_COPY[status]}</span>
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
        <span className="overlay-map__conf">{percent}%</span>
      </div>
    </div>
  );
}
