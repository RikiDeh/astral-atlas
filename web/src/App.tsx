import { useCallback, useEffect, useMemo, useState } from "react";
import { MapCanvas, type MapFocus } from "./components/MapCanvas";
import { MarkerPanel, type CategoryInfo } from "./components/MarkerPanel";
import { TelemetryPanel } from "./components/TelemetryPanel";
import { TopBar } from "./components/TopBar";
import { stateLabel } from "./components/StatusBadge";
import { useCollected } from "./hooks/useCollected";
import { useTrackerSocket } from "./hooks/useTrackerSocket";
import { categoryColor, defaultWsUrl } from "./lib/mapCoords";
import {
  loadManifest,
  loadMarkers,
  loadRegionMarkers,
  loadRegions,
  type ManifestLoad,
  type MarkersLoad,
} from "./lib/mapData";
import type { MapRegion, TrackState } from "./lib/types";

const WS_STORAGE_KEY = "wuwa.wsUrl";

function resolveWsUrl(): string {
  if (typeof window === "undefined") return defaultWsUrl();
  const override = new URLSearchParams(window.location.search).get("ws");
  if (override && /^wss?:\/\//.test(override)) return override;
  try {
    const stored = window.localStorage.getItem(WS_STORAGE_KEY);
    if (stored && /^wss?:\/\//.test(stored)) return stored;
  } catch {
    // Storage is optional; fall through to the localhost default.
  }
  return defaultWsUrl();
}

function BootScreen() {
  return (
    <div className="boot" role="status" aria-label="Opening the atlas">
      <div className="boot__ring" aria-hidden="true">
        <span />
        <span />
      </div>
      <p className="micro-label">WuWa Field Instrument</p>
      <h1 className="boot__title">
        Astral <em>Atlas</em>
      </h1>
      <p className="boot__hint">Opening the atlas…</p>
    </div>
  );
}

export default function App() {
  const [manifestLoad, setManifestLoad] = useState<ManifestLoad | null>(null);
  const [markersLoad, setMarkersLoad] = useState<MarkersLoad | null>(null);
  const [regions, setRegions] = useState<MapRegion[]>([]);
  const [activeRegionId, setActiveRegionId] = useState<string | null>(null);
  const [tileWarning, setTileWarning] = useState(false);
  const [warningDismissed, setWarningDismissed] = useState(false);
  const [follow, setFollow] = useState(true);
  const [query, setQuery] = useState("");
  const [hiddenCategories, setHiddenCategories] = useState<Set<string>>(new Set());
  const [hideCollected, setHideCollected] = useState(false);
  const [selectedId, setSelectedId] = useState<string | null>(null);
  const [focus, setFocus] = useState<MapFocus | null>(null);
  const [mobilePanel, setMobilePanel] = useState<"none" | "signal" | "index">("none");

  const { collected, toggle, clear } = useCollected();
  const wsUrl = useMemo(resolveWsUrl, []);
  const { payload, status } = useTrackerSocket(wsUrl);

  useEffect(() => {
    let cancelled = false;
    void loadRegions().then((result) => {
      if (cancelled) return;
      if (result.available) {
        setRegions(result.regions);
        const fromUrl =
          typeof window !== "undefined"
            ? new URLSearchParams(window.location.search).get("region")
            : null;
        const initial =
          result.regions.find((item) => item.region === fromUrl)?.region ??
          result.regions.find((item) => item.region === "jinzhou")?.region ??
          result.regions[0].region;
        setActiveRegionId(initial);
        return;
      }
      // Legacy single-map fallback (no regions.json).
      void loadManifest().then((load) => {
        if (cancelled) return;
        setManifestLoad(load);
        if (!load.available) setTileWarning(true);
      });
      void loadMarkers().then((load) => {
        if (!cancelled) setMarkersLoad(load);
      });
    });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    if (activeRegionId === null) return;
    const region = regions.find((item) => item.region === activeRegionId);
    if (!region) return;
    let cancelled = false;
    setManifestLoad({
      available: true,
      manifest: {
        width: region.width,
        height: region.height,
        tileSize: 256,
        minZoom: 0,
        maxZoom: region.maxZoom,
        tileCount: region.tileCount,
      },
    });
    setMarkersLoad(null);
    void loadRegionMarkers(region.markersPath).then((load) => {
      if (!cancelled) setMarkersLoad(load);
    });
    return () => {
      cancelled = true;
    };
  }, [activeRegionId, regions]);

  useEffect(() => {
    try {
      window.localStorage.setItem(WS_STORAGE_KEY, wsUrl);
    } catch {
      // Ignore storage failures.
    }
  }, [wsUrl]);

  useEffect(() => {
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") {
        setSelectedId(null);
        setMobilePanel("none");
      }
    };
    window.addEventListener("keydown", onKeyDown);
    return () => window.removeEventListener("keydown", onKeyDown);
  }, []);

  const markers = markersLoad?.markers ?? [];
  const selected = useMemo(
    () => markers.find((marker) => marker.id === selectedId) ?? null,
    [markers, selectedId],
  );

  const categories: CategoryInfo[] = useMemo(() => {
    const counts = new Map<string, number>();
    for (const marker of markers) {
      counts.set(marker.category, (counts.get(marker.category) ?? 0) + 1);
    }
    return [...counts.entries()]
      .sort(([left], [right]) => left.localeCompare(right))
      .map(([name, count]) => ({ name, count, color: categoryColor(name) }));
  }, [markers]);

  const searchedMarkers = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return markers.filter((marker) => {
      if (hiddenCategories.has(marker.category)) return false;
      if (!needle) return true;
      const haystack =
        `${marker.name} ${marker.category} ${marker.description ?? ""}`.toLowerCase();
      return haystack.includes(needle);
    });
  }, [markers, hiddenCategories, query]);

  const visibleMarkers = useMemo(() => {
    if (!hideCollected) return searchedMarkers;
    return searchedMarkers.filter((marker) => !collected.has(marker.id));
  }, [searchedMarkers, hideCollected, collected]);

  const state: TrackState =
    status === "open" ? payload?.state ?? "SEARCHING" : "DISCONNECTED";
  const position =
    payload !== null && payload.x !== null && payload.y !== null
      ? { x: payload.x, y: payload.y }
      : null;
  const confidence = payload?.confidence ?? 0;

  // Auto-follow the region the tracker reports (only while following live).
  const serverRegion = payload?.region ?? null;
  useEffect(() => {
    if (!follow || !serverRegion) return;
    if (!regions.some((item) => item.region === serverRegion)) return;
    setActiveRegionId((current) =>
      current === serverRegion ? current : serverRegion,
    );
  }, [follow, serverRegion, regions]);

  const toggleCategory = useCallback((name: string) => {
    setHiddenCategories((previous) => {
      const next = new Set(previous);
      if (next.has(name)) next.delete(name);
      else next.add(name);
      return next;
    });
  }, []);

  const resetFilters = useCallback(() => {
    setQuery("");
    setHiddenCategories(new Set());
    setHideCollected(false);
  }, []);

  const focusMarker = useCallback((marker: { id: string; x: number; y: number }) => {
    setFollow(false);
    setSelectedId(marker.id);
    setFocus({ x: marker.x, y: marker.y, seq: Date.now() });
    setMobilePanel("none");
  }, []);

  const onSelectMarker = useCallback((id: string | null) => {
    setSelectedId(id);
  }, []);

  if (manifestLoad === null) return <BootScreen />;

  const { manifest } = manifestLoad;
  const activeRegion =
    regions.find((item) => item.region === activeRegionId) ?? null;
  const tilesPath = activeRegion?.tilesPath ?? "/tiles/{z}/{x}/{y}.png";
  const sourceLabel =
    markersLoad === null
      ? "Loading index…"
      : markersLoad.source === "none"
        ? "No marker file"
        : markersLoad.source;
  const mapLabel = manifestLoad.available
    ? `${activeRegion?.region ?? "Local chart"} · ${manifest.width}×${manifest.height}`
    : "Chart unavailable";

  return (
    <div
      className={`app ${
        mobilePanel === "none" ? "" : `app--panel-${mobilePanel}`
      }`}
    >
      <div className="atmosphere" aria-hidden="true" />

      <TopBar
        connection={status}
        wsUrl={wsUrl}
        mapLabel={mapLabel}
        regions={regions}
        activeRegion={activeRegionId}
        onRegion={setActiveRegionId}
      />

      <main className="stage">
        <MapCanvas
          key={activeRegionId ?? "legacy"}
          width={manifest.width}
          height={manifest.height}
          maxZoom={manifest.maxZoom}
          tilesPath={tilesPath}
          follow={follow}
          focus={focus}
          position={position}
          state={state}
          markers={visibleMarkers}
          collected={collected}
          selectedId={selectedId}
          onSelectMarker={onSelectMarker}
          onManualPan={() => setFollow(false)}
          onTileError={() => setTileWarning(true)}
        />

        <div className="rail rail--left">
          <TelemetryPanel
            state={state}
            confidence={confidence}
            position={position}
            receivedAt={payload?.receivedAt ?? null}
            follow={follow}
            onToggleFollow={() => setFollow((value) => !value)}
            connection={status}
            wsUrl={wsUrl}
          />
          <div className="legend hud-panel" aria-label="Map legend">
            <p className="micro-label">Reading the chart</p>
            <dl className="legend__list">
              <div>
                <dt>
                  <span className="legend__pin" aria-hidden="true" />
                  Live fix
                </dt>
                <dd>Character position</dd>
              </div>
              <div>
                <dt>
                  <span className="legend__diamond" aria-hidden="true" />
                  Charted mark
                </dt>
                <dd>Logged landmarks</dd>
              </div>
            </dl>
            <p className="legend__note">
              Passive screen capture only. No memory access, no input automation.
            </p>
          </div>
        </div>

        <div className="rail rail--right">
          <MarkerPanel
            markers={visibleMarkers}
            totalCount={markers.length}
            categories={categories}
            hiddenCategories={hiddenCategories}
            onToggleCategory={toggleCategory}
            query={query}
            onQuery={setQuery}
            hideCollected={hideCollected}
            onToggleHideCollected={() => setHideCollected((value) => !value)}
            collected={collected}
            selected={selected}
            onSelect={setSelectedId}
            onFocus={focusMarker}
            onToggleCollected={toggle}
            onClearCollected={clear}
            onResetFilters={resetFilters}
            sourceLabel={sourceLabel}
          />
        </div>

        {tileWarning && !warningDismissed ? (
          <div className="notice hud-panel" role="alert">
            <div>
              <p className="micro-label">Chart tiles missing</p>
              <p>
                Generate the local tile pyramid, then reload:{" "}
                <code>python scripts/generate_tiles.py &lt;map.png&gt;</code>
              </p>
            </div>
            <button type="button" onClick={() => setWarningDismissed(true)}>
              Dismiss
            </button>
          </div>
        ) : null}

        <p className="sr-only" aria-live="polite">
          Tracker {stateLabel(state).toLowerCase()}, confidence{" "}
          {Math.round(Math.min(1, Math.max(0, confidence)) * 100)} percent.
        </p>
      </main>

      <footer className="footerstrip">
        <span className="footerstrip__hint">
          Drag to pan · Scroll to zoom · Click a mark to inspect
        </span>
        <span className="footerstrip__mid">
          {manifestLoad.available
            ? `Zoom 0–${manifest.maxZoom} · ${manifest.tileCount} tiles`
            : "Fallback view · tiles offline"}
        </span>
        <span className="footerstrip__legal">Fan-made, non-commercial · assets stay local</span>
      </footer>

      <nav className="mobile-tabs" aria-label="Panels">
        <button
          type="button"
          className={mobilePanel === "none" ? "is-active" : ""}
          onClick={() => setMobilePanel("none")}
        >
          <span aria-hidden="true">◈</span> Map
        </button>
        <button
          type="button"
          className={mobilePanel === "signal" ? "is-active" : ""}
          onClick={() => setMobilePanel((panel) => (panel === "signal" ? "none" : "signal"))}
        >
          <span aria-hidden="true">◎</span> Signal
        </button>
        <button
          type="button"
          className={mobilePanel === "index" ? "is-active" : ""}
          onClick={() => setMobilePanel((panel) => (panel === "index" ? "none" : "index"))}
        >
          <span aria-hidden="true">❖</span> Index
        </button>
      </nav>

      {mobilePanel === "none" ? null : (
        <button
          type="button"
          className="scrim"
          aria-label="Close panel"
          onClick={() => setMobilePanel("none")}
        />
      )}
    </div>
  );
}
