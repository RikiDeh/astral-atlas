import { useCallback, useEffect, useMemo, useState } from "react";
import { MapCanvas, type MapFocus } from "./components/MapCanvas";
import { MarkerPanel, type CategoryInfo } from "./components/MarkerPanel";
import { OverlayControl } from "./components/OverlayControl";
import { OverlayHud } from "./components/OverlayHud";
import { TelemetryPanel } from "./components/TelemetryPanel";
import { TopBar } from "./components/TopBar";
import { stateLabel } from "./components/StatusBadge";
import { useCollected } from "./hooks/useCollected";
import { useOverlayControl } from "./hooks/useOverlayControl";
import { useTrackerControl } from "./hooks/useTrackerControl";
import { useTrackerSocket } from "./hooks/useTrackerSocket";
import { categoryColor, defaultWsUrl } from "./lib/mapCoords";
import { loadAllDotOffsets, saveDotOffset } from "./lib/dotOffset";
import {
  loadRegionMarkers,
  loadRegions,
  type MarkersLoad,
} from "./lib/mapData";
import { nearestMarker, quickMarkRadius } from "./lib/quickMark";
import type {
  MapRegion,
  TrackState,
  TrackerPayload,
} from "./lib/types";

const WS_STORAGE_KEY = "wuwa.wsUrl";
const MAP_STORAGE_KEY = "wuwa.activeMap";

/** Old Kuro region ids that map onto the appsample chart catalog. */
const LEGACY_MAP_ALIASES: Record<string, string> = {
  huanglong: "main",
  jinzhou: "main",
  blackshores: "main",
  overworld: "main",
  laguna: "rinascita",
  lowervault: "vault",
  qiqiu: "septimont",
  roysurface: "roya",
  darkplain: "dimmr",
  mengshutianluo: "simulacrum",
  timeriftruins: "tethys",
};

/** Project the raw HUD coordinate through a chart's HUD -> pixel affine. */
function projectHud(
  region: MapRegion,
  world: { x: number; y: number } | null | undefined,
): { x: number; y: number } | null {
  if (!world || !region.hudToChart) return null;
  const { A, t } = region.hudToChart;
  const x = A[0][0] * world.x + A[0][1] * world.y + t[0];
  const y = A[1][0] * world.x + A[1][1] * world.y + t[1];
  if (!Number.isFinite(x) || !Number.isFinite(y)) return null;
  if (x < 0 || y < 0 || x > region.width || y > region.height) return null;
  return { x, y };
}

/** Place a tracker payload on a display map using its member-region offsets. */
function matchOnMap(
  region: MapRegion,
  payload: TrackerPayload | null,
): { x: number; y: number } | null {
  if (!payload) return null;
  const matches = payload.matches ?? [];
  for (const member of region.members) {
    const match = matches.find((item) => item.region === member.region);
    if (match) {
      return { x: match.x + member.offsetX, y: match.y + member.offsetY };
    }
    // Backward compatibility with a tracker that does not publish matches yet.
    if (
      matches.length === 0 &&
      payload.region === member.region &&
      payload.x !== null &&
      payload.y !== null
    ) {
      return {
        x: payload.x + member.offsetX,
        y: payload.y + member.offsetY,
      };
    }
  }
  // Older tracker payloads without chart matches still carry the raw HUD
  // coordinate; place it with the chart's published affine.
  if (matches.length === 0) return projectHud(region, payload.world);
  return null;
}

function storedMapId(): string | null {
  try {
    return window.localStorage.getItem(MAP_STORAGE_KEY);
  } catch {
    return null;
  }
}

function resolveWsUrl(desktopPort: number | null): string {
  if (typeof window === "undefined") return defaultWsUrl();
  const override = new URLSearchParams(window.location.search).get("ws");
  if (override && /^wss?:\/\//.test(override)) return override;
  // The desktop shell pins the tracker port it started; it outranks a value
  // saved from an earlier browser session on another port.
  if (desktopPort !== null) {
    const hostname = window.location.hostname || "127.0.0.1";
    const protocol = window.location.protocol === "https:" ? "wss" : "ws";
    return `${protocol}://${hostname}:${desktopPort}`;
  }
  try {
    const stored = window.localStorage.getItem(WS_STORAGE_KEY);
    if (stored && /^wss?:\/\//.test(stored)) return stored;
  } catch {
    // Storage is optional; fall through to the localhost default.
  }
  return defaultWsUrl();
}

/**
 * The desktop shell serves ``/app-config.json`` next to the bundle so the UI
 * can find the tracker port it started. A plain dev server has no such file,
 * so the port stays ``null`` and the usual resolution applies.
 */
function useDesktopTrackerPort(): number | null {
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
        // Not running in the desktop shell; ignore.
      });
    return () => {
      cancelled = true;
    };
  }, []);
  return port;
}

/**
 * Whether the app window is in the background. Decorative CSS animations
 * (pulse, reticle spin, breathing dots) are paused while it is not focused:
 * WebKitGTK keeps repainting those layers, which steals CPU from the game or
 * a video playing in front of the app.
 */
function useWindowFocused(): boolean {
  const [focused, setFocused] = useState(true);
  useEffect(() => {
    const onFocus = () => setFocused(true);
    const onBlur = () => setFocused(false);
    const onVisibility = () => setFocused(!document.hidden);
    window.addEventListener("focus", onFocus);
    window.addEventListener("blur", onBlur);
    document.addEventListener("visibilitychange", onVisibility);
    setFocused(!document.hidden && document.hasFocus());
    return () => {
      window.removeEventListener("focus", onFocus);
      window.removeEventListener("blur", onBlur);
      document.removeEventListener("visibilitychange", onVisibility);
    };
  }, []);
  return focused;
}

function BootScreen({ failed = false }: { failed?: boolean }) {
  return (
    <div
      className="boot"
      role="status"
      aria-label={failed ? "Atlas unavailable" : "Opening the atlas"}
    >
      <div className="boot__ring" aria-hidden="true">
        <span />
        <span />
      </div>
      <p className="micro-label">WuWa Field Instrument</p>
      <h1 className="boot__title">
        Astral <em>Atlas</em>
      </h1>
      {failed ? (
        <p className="boot__hint">
          Chart catalog missing. Build it, then reload:{" "}
          <code>python scripts/build_web_regions.py --all</code>
        </p>
      ) : (
        <p className="boot__hint">Opening the atlas…</p>
      )}
    </div>
  );
}

export default function App() {
  const overlayMode =
    typeof window !== "undefined" &&
    new URLSearchParams(window.location.search).get("overlay") === "1";
  if (overlayMode) return <OverlayHud />;
  return <AtlasApp />;
}

function AtlasApp() {
  const [markersLoad, setMarkersLoad] = useState<{
    regionId: string | null;
    load: MarkersLoad;
  } | null>(null);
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
  // Per-map correction for the live dot (saved in localStorage).
  const [dotOffsets, setDotOffsets] = useState<Record<string, { x: number; y: number }>>(
    loadAllDotOffsets,
  );

  const nudgeDot = useCallback(
    (dx: number, dy: number) => {
      if (!activeRegionId) return;
      setDotOffsets((previous) => {
        const current = previous[activeRegionId] ?? { x: 0, y: 0 };
        const next = {
          ...previous,
          [activeRegionId]: { x: current.x + dx, y: current.y + dy },
        };
        saveDotOffset(activeRegionId, next[activeRegionId]);
        return next;
      });
    },
    [activeRegionId],
  );

  const resetDot = useCallback(() => {
    if (!activeRegionId) return;
    setDotOffsets((previous) => {
      const next = { ...previous };
      delete next[activeRegionId];
      saveDotOffset(activeRegionId, { x: 0, y: 0 });
      return next;
    });
  }, [activeRegionId]);

  const { collected, toggle, clear } = useCollected();
  const desktopPort = useDesktopTrackerPort();
  const windowFocused = useWindowFocused();
  const wsUrl = useMemo(() => resolveWsUrl(desktopPort), [desktopPort]);
  const { payload, status } = useTrackerSocket(wsUrl);
  const trackerControl = useTrackerControl();
  const overlayControl = useOverlayControl();
  const [quickMarkNotice, setQuickMarkNotice] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    void loadRegions().then((result) => {
      if (cancelled) return;
      if (result.available) {
        setRegions(result.regions);
        const byId = new Map(result.regions.map((item) => [item.region, item]));
        const byMember = new Map<string, string>();
        for (const item of result.regions) {
          for (const member of item.members) {
            if (!byMember.has(member.region)) {
              byMember.set(member.region, item.region);
            }
          }
        }
        const fromUrl =
          typeof window !== "undefined"
            ? new URLSearchParams(window.location.search).get("region")
            : null;
        let initial: string | undefined;
        for (const candidate of [fromUrl, storedMapId()]) {
          if (!candidate) continue;
          if (byId.has(candidate)) {
            initial = candidate;
            break;
          }
          // Old links / saved ids like "jinzhou" resolve to their big map.
          const legacy = LEGACY_MAP_ALIASES[candidate];
          if (legacy && byId.has(legacy)) {
            initial = legacy;
            break;
          }
          const alias = byMember.get(candidate);
          if (alias) {
            initial = alias;
            break;
          }
        }
        setActiveRegionId(
          initial ?? byId.get("main")?.region ?? result.regions[0].region,
        );
        return;
      }
      setTileWarning(true);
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
    void loadRegionMarkers(region.markersPath).then((load) => {
      if (!cancelled) setMarkersLoad({ regionId: region.region, load });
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
    if (activeRegionId === null) return;
    try {
      window.localStorage.setItem(MAP_STORAGE_KEY, activeRegionId);
    } catch {
      // Ignore storage failures.
    }
  }, [activeRegionId]);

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

  const activeRegion =
    regions.find((item) => item.region === activeRegionId) ?? null;
  // Ignore the previous map's marker index for the frame before the new one
  // arrives; otherwise combined-map switches briefly show misplaced markers.
  const activeMarkersLoad =
    markersLoad !== null && activeRegion !== null &&
    markersLoad.regionId === activeRegion.region
      ? markersLoad.load
      : null;
  const markers = activeMarkersLoad?.markers ?? [];
  const selected = useMemo(
    () => markers.find((marker) => marker.id === selectedId) ?? null,
    [markers, selectedId],
  );

  // The index groups by the catalog's filter group (Enemies, Gatherables…)
  // when the marker has one, falling back to the legacy category.
  const categories: CategoryInfo[] = useMemo(() => {
    const counts = new Map<string, number>();
    for (const marker of markers) {
      const name = marker.group ?? marker.category;
      counts.set(name, (counts.get(name) ?? 0) + 1);
    }
    const order = [
      "Featured",
      "Battle",
      "Ascension Material",
      "Mineral",
      "Monster",
      "Others",
    ];
    const rank = (name: string) => {
      const index = order.indexOf(name);
      return index === -1 ? order.length : index;
    };
    return [...counts.entries()]
      .sort(([left], [right]) => {
        const diff = rank(left) - rank(right);
        return diff !== 0 ? diff : left.localeCompare(right);
      })
      .map(([name, count]) => ({ name, count, color: categoryColor(name) }));
  }, [markers]);

  const searchedMarkers = useMemo(() => {
    const needle = query.trim().toLowerCase();
    return markers.filter((marker) => {
      const group = marker.group ?? marker.category;
      if (hiddenCategories.has(group)) return false;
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

  // ``collected`` spans every chart in localStorage; progress belongs to the
  // active chart only.
  const foundCount = useMemo(() => {
    let found = 0;
    for (const marker of markers) {
      if (collected.has(marker.id)) found += 1;
    }
    return found;
  }, [markers, collected]);

  const state: TrackState =
    status === "open" ? payload?.state ?? "SEARCHING" : "DISCONNECTED";
  const confidence = payload?.confidence ?? 0;

  // Map every source region (e.g. jinzhou) to the display map that owns it
  // (huanglong), so following the player lands on the big map.
  const mapForSource = useMemo(() => {
    const lookup = new Map<string, string>();
    for (const item of regions) {
      lookup.set(item.region, item.region);
      for (const member of item.members) {
        if (!lookup.has(member.region)) lookup.set(member.region, item.region);
      }
    }
    return lookup;
  }, [regions]);

  // Following is explicit: the chart changes only when the player asks to
  // follow ("Follow player" / "Center me"), never silently while they browse
  // another chart. Clicking follow always lands on the chart that owns the
  // player's current region, even when the old chart also contains the
  // coordinate (layered maps overlap).
  const playerTarget = useCallback(
    (current: TrackerPayload | null, _activeId: string | null): string | null => {
      if (current === null) return null;
      const matches = current.matches ?? [];
      const source = current.region ?? matches[0]?.region ?? null;
      if (!source) return null;
      return mapForSource.get(source) ?? null;
    },
    [mapForSource],
  );

  const followPlayer = useCallback(() => {
    setFollow(true);
    const target = playerTarget(payload, activeRegionId);
    if (target && target !== activeRegionId) setActiveRegionId(target);
  }, [payload, activeRegionId, playerTarget]);

  const toggleFollow = useCallback(() => {
    if (!follow) {
      followPlayer();
      return;
    }
    const target = playerTarget(payload, activeRegionId);
    if (target && target !== activeRegionId) {
      // Still following, but the player moved to another chart: jump there.
      setActiveRegionId(target);
      return;
    }
    setFollow(false);
  }, [follow, followPlayer, payload, activeRegionId, playerTarget]);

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

  // Quick-mark hotkey (Q): mark the nearest marker to the live dot as found,
  // or unmark it. Works from any panel; skips typing in inputs and modifier
  // combinations. The radius scales with the chart width so it feels the same
  // on every map.
  useEffect(() => {
    const onQuickMark = (event: KeyboardEvent) => {
      if (event.key.toLowerCase() !== "q" || event.repeat) return;
      if (event.ctrlKey || event.metaKey || event.altKey) return;
      const target = event.target as HTMLElement | null;
      if (
        target &&
        (target.tagName === "INPUT" ||
          target.tagName === "TEXTAREA" ||
          target.isContentEditable)
      ) {
        return;
      }
      if (!activeRegion) return;
      const point = matchOnMap(activeRegion, payload);
      if (!point) {
        setQuickMarkNotice("Quick-mark: no live fix to mark yet.");
        return;
      }
      const hit = nearestMarker(markers, point, quickMarkRadius(activeRegion.width));
      if (!hit) {
        setQuickMarkNotice("Quick-mark: no marker within reach of the live fix.");
        return;
      }
      const wasCollected = collected.has(hit.marker.id);
      toggle(hit.marker.id);
      setSelectedId(hit.marker.id);
      setQuickMarkNotice(
        `${wasCollected ? "Unmarked" : "Marked"} ${hit.marker.name} (${Math.round(hit.distance)} px away).`,
      );
    };
    window.addEventListener("keydown", onQuickMark);
    return () => window.removeEventListener("keydown", onQuickMark);
  }, [activeRegion, payload, markers, collected, toggle]);

  // The quick-mark toast fades after a few seconds; the aria-live region
  // already announces the result to screen readers.
  useEffect(() => {
    if (quickMarkNotice === null) return;
    const timer = window.setTimeout(() => setQuickMarkNotice(null), 3200);
    return () => window.clearTimeout(timer);
  }, [quickMarkNotice]);

  // Derive the active manifest synchronously from the selected region so a map
  // switch never mounts the new tile URL with the previous region's bounds
  // (that race requested phantom edge tiles and lit the missing-pyramid toast).
  if (activeRegion === null) return <BootScreen failed={tileWarning} />;
  const manifest = {
    width: activeRegion.width,
    height: activeRegion.height,
    tileSize: 256,
    minZoom: 0,
    maxZoom: activeRegion.maxZoom,
    tileCount: activeRegion.tileCount,
  };

  // Plot the dot in the active map's pixel space; null when the fix belongs
  // to another chart (overlapping sub-map coordinates stay visible here).
  const position = matchOnMap(activeRegion, payload);
  const followTarget = playerTarget(payload, activeRegionId);
  const playerElsewhere =
    followTarget !== null && followTarget !== activeRegionId;
  const tilesPath = activeRegion.tilesPath;
  const sourceLabel =
    activeMarkersLoad === null
      ? "Loading index…"
      : activeMarkersLoad.source === "none"
        ? "No marker file"
        : activeMarkersLoad.source;
  const mapLabel = `${activeRegion.label} · ${manifest.width}×${manifest.height}`;

  return (
    <div
      className={`app ${
        mobilePanel === "none" ? "" : `app--panel-${mobilePanel}`
      } ${windowFocused ? "" : "app--unfocused"}`}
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
          key={activeRegionId ?? "chart"}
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
          onEnableFollow={followPlayer}
          locatable={position !== null || playerElsewhere}
          onTileError={() => setTileWarning(true)}
          dotOffsets={dotOffsets}
          activeMapId={activeRegionId}
          onNudgeDot={nudgeDot}
          onResetDot={resetDot}
        />

        <div className="rail rail--left">
          <TelemetryPanel
            state={state}
            confidence={confidence}
            position={position}
            world={payload?.world ?? null}
            receivedAt={payload?.receivedAt ?? null}
            follow={follow}
            onToggleFollow={toggleFollow}
            playerElsewhere={playerElsewhere}
            connection={status}
            wsUrl={wsUrl}
            trackerControl={trackerControl}
          />
          <OverlayControl control={overlayControl} />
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
                <dd>Found landmarks</dd>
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
            foundCount={foundCount}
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
                <code>python scripts/build_web_regions.py --all</code>
              </p>
            </div>
            <button type="button" onClick={() => setWarningDismissed(true)}>
              Dismiss
            </button>
          </div>
        ) : null}

        {quickMarkNotice !== null ? (
          <div className="notice notice--quick hud-panel" role="status">
            <div>
              <p className="micro-label">Quick-mark · Q</p>
              <p>{quickMarkNotice}</p>
            </div>
          </div>
        ) : null}

        <p className="sr-only" aria-live="polite">
          Tracker {stateLabel(state).toLowerCase()}, confidence{" "}
          {Math.round(Math.min(1, Math.max(0, confidence)) * 100)} percent.
        </p>
      </main>

      <footer className="footerstrip">
        <span className="footerstrip__hint">
          Drag to pan · Scroll to zoom · Click a marker · Q marks nearest to the live fix
        </span>
        <span className="footerstrip__mid">
          Zoom 0–{manifest.maxZoom} · {manifest.tileCount} tiles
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
