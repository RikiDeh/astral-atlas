import { useEffect, useRef, useState } from "react";
import type { MapRegion } from "../lib/types";

interface MapSwitcherProps {
  regions: MapRegion[];
  activeRegion: string | null;
  onRegion: (id: string) => void;
}

interface MapGroup {
  name: string;
  items: MapRegion[];
}

function groupRegions(regions: MapRegion[]): MapGroup[] {
  const groups: MapGroup[] = [];
  for (const region of regions) {
    const last = groups[groups.length - 1];
    if (last && last.name === region.group) {
      last.items.push(region);
    } else {
      const existing = groups.find((group) => group.name === region.group);
      if (existing) existing.items.push(region);
      else groups.push({ name: region.group, items: [region] });
    }
  }
  return groups;
}

function MapGlyph() {
  return (
    <svg className="map-switcher__glyph" viewBox="0 0 24 24" aria-hidden="true">
      <path d="M3.5 6.2 9 3.8l6 2.4 5.5-2.4v14l-5.5 2.4-6-2.4-5.5 2.4Z" />
      <path d="M9 3.8v14M15 6.2v14" />
    </svg>
  );
}

function ChevronGlyph() {
  return (
    <svg className="map-switcher__chevron" viewBox="0 0 24 24" aria-hidden="true">
      <path d="m6.5 9.5 5.5 5.5 5.5-5.5" />
    </svg>
  );
}

/**
 * Friendly map picker grouped by continent/region instead of a raw lowercase
 * region id dropdown. Overworld provinces are folded into their big maps
 * (Huanglong, Rinascita); layered maps stay listed under their parent area.
 */
export function MapSwitcher({
  regions,
  activeRegion,
  onRegion,
}: MapSwitcherProps) {
  const [open, setOpen] = useState(false);
  const [query, setQuery] = useState("");
  const rootRef = useRef<HTMLDivElement | null>(null);
  const current =
    regions.find((region) => region.region === activeRegion) ?? null;
  const needle = query.trim().toLowerCase();
  const filtered = needle
    ? regions.filter(
        (region) =>
          region.label.toLowerCase().includes(needle) ||
          region.region.toLowerCase().includes(needle),
      )
    : regions;
  const groups = groupRegions(filtered);
  const showGroupLabels = groups.length > 1;

  useEffect(() => {
    if (!open) return;
    const onPointerDown = (event: PointerEvent) => {
      const root = rootRef.current;
      if (root && !root.contains(event.target as Node)) setOpen(false);
    };
    const onKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape") setOpen(false);
    };
    document.addEventListener("pointerdown", onPointerDown);
    document.addEventListener("keydown", onKeyDown);
    return () => {
      document.removeEventListener("pointerdown", onPointerDown);
      document.removeEventListener("keydown", onKeyDown);
    };
  }, [open]);

  return (
    <div className="map-switcher" ref={rootRef}>
      <button
        type="button"
        className={`map-switcher__trigger ${open ? "is-open" : ""}`}
        aria-expanded={open}
        aria-haspopup="true"
        aria-controls="map-switcher-menu"
        onClick={() => setOpen((value) => !value)}
        title="Choose which map to display"
      >
        <MapGlyph />
        <span className="map-switcher__text">
          <span className="map-switcher__kicker">
            {current
              ? current.group &&
                current.group !== "Atlas" &&
                current.group !== current.label
                ? current.group
                : current.kind === "subworld"
                  ? "Layered chart"
                  : "Surface chart"
              : "Chart"}
          </span>
          <span className="map-switcher__label">
            {current?.label ?? "Choose map"}
          </span>
        </span>
        {current ? (
          <span
            className={`map-switcher__kind ${
              current.kind === "subworld" ? "is-layered" : ""
            }`}
          >
            {current.kind === "subworld" ? "Layered" : "Surface"}
          </span>
        ) : null}
        <ChevronGlyph />
      </button>

      {open ? (
        <div
          className="map-switcher__menu"
          id="map-switcher-menu"
          aria-label="Choose a map"
        >
          <input
            className="map-switcher__search"
            type="search"
            value={query}
            placeholder="Search maps…"
            aria-label="Search maps"
            onChange={(event) => setQuery(event.target.value)}
          />
          {groups.length === 0 ? (
            <p className="map-switcher__empty">No matching map</p>
          ) : null}
          {groups.map((group) => (
            <div className="map-switcher__group" key={group.name}>
              {showGroupLabels ? (
                <p className="map-switcher__group-label">{group.name}</p>
              ) : null}
              {group.items.map((item) => {
                const active = item.region === activeRegion;
                return (
                  <button
                    key={item.region}
                    type="button"
                    className={`map-switcher__option ${
                      active ? "is-active" : ""
                    }`}
                    aria-current={active ? "true" : undefined}
                    onClick={() => {
                      onRegion(item.region);
                      setOpen(false);
                      setQuery("");
                    }}
                  >
                    <span
                      className={`map-switcher__mark ${
                        item.kind === "subworld" ? "is-layered" : ""
                      }`}
                      aria-hidden="true"
                    />
                    <span className="map-switcher__option-text">
                      <span className="map-switcher__option-name">
                        {item.label}
                      </span>
                      <span className="map-switcher__option-meta">
                        {item.kind === "subworld"
                          ? "Layered map"
                          : "Overworld"}
                        {typeof item.markerCount === "number" &&
                        item.markerCount > 0
                          ? ` · ${item.markerCount.toLocaleString("en-US")} marks`
                          : ""}
                      </span>
                    </span>
                    {active ? (
                      <span className="map-switcher__check" aria-hidden="true">
                        ✓
                      </span>
                    ) : null}
                  </button>
                );
              })}
            </div>
          ))}
        </div>
      ) : null}
    </div>
  );
}
