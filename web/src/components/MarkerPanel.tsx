import { useEffect, useRef, useState, type CSSProperties } from "react";
import type { MapMarker } from "../lib/types";
import { categoryColor, roundCoord } from "../lib/mapCoords";

export interface CategoryInfo {
  name: string;
  count: number;
  color: string;
}

interface MarkerPanelProps {
  markers: MapMarker[];
  totalCount: number;
  foundCount: number;
  categories: CategoryInfo[];
  hiddenCategories: Set<string>;
  onToggleCategory: (name: string) => void;
  query: string;
  onQuery: (value: string) => void;
  hideCollected: boolean;
  onToggleHideCollected: () => void;
  collected: Set<string>;
  selected: MapMarker | null;
  onSelect: (id: string | null) => void;
  onFocus: (marker: MapMarker) => void;
  onToggleCollected: (id: string) => void;
  onClearCollected: () => void;
  onResetFilters: () => void;
  sourceLabel: string;
}

function SearchGlyph() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <circle cx="10.5" cy="10.5" r="6.5" />
      <path d="M15.5 15.5 21 21" />
    </svg>
  );
}

function CloseGlyph() {
  return (
    <svg viewBox="0 0 24 24" aria-hidden="true">
      <path d="M6 6l12 12M18 6 6 18" />
    </svg>
  );
}

export function MarkerPanel({
  markers,
  totalCount,
  foundCount,
  categories,
  hiddenCategories,
  onToggleCategory,
  query,
  onQuery,
  hideCollected,
  onToggleHideCollected,
  collected,
  selected,
  onSelect,
  onFocus,
  onToggleCollected,
  onClearCollected,
  onResetFilters,
  sourceLabel,
}: MarkerPanelProps) {
  const listRef = useRef<HTMLDivElement | null>(null);
  const progress =
    totalCount === 0 ? 0 : Math.min(100, (foundCount / totalCount) * 100);

  // The imported regions ship thousands of marks; rendering them all at once
  // freezes the browser. Window the list and grow it on demand.
  const PAGE = 200;
  const [limit, setLimit] = useState(PAGE);
  const shown = markers.slice(0, limit);

  useEffect(() => {
    setLimit(PAGE);
  }, [query, hiddenCategories, hideCollected]);

  useEffect(() => {
    if (!selected) return;
    const index = markers.findIndex((marker) => marker.id === selected.id);
    if (index >= limit) {
      setLimit(index + PAGE / 2);
      return;
    }
    const list = listRef.current;
    if (!list) return;
    const selector = `[data-marker-id="${CSS.escape(selected.id)}"]`;
    const node = list.querySelector<HTMLElement>(selector);
    node?.scrollIntoView({ block: "nearest", behavior: "smooth" });
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [selected?.id, limit]);

  return (
    <section className="index hud-panel" aria-label="Wayfinder index">
      <header className="index__head">
        <div>
          <p className="micro-label">Wayfinder Index</p>
          <h2 className="index__title">Chart &amp; Cache</h2>
        </div>
        <div className="index__progress" aria-label={`${foundCount} of ${totalCount} marked as found`}>
          <span className="index__progress-value">
            {String(foundCount).padStart(2, "0")}
            <span> / {String(totalCount).padStart(2, "0")}</span>
          </span>
          <span className="index__progress-track">
            <span style={{ width: `${progress}%` }} />
          </span>
        </div>
      </header>

      <div className="index__search">
        <SearchGlyph />
        <input
          type="search"
          value={query}
          onChange={(event) => onQuery(event.target.value)}
          placeholder="Search markers by name or type"
          aria-label="Search markers"
        />
        {query ? (
          <button type="button" onClick={() => onQuery("")} aria-label="Clear search">
            <CloseGlyph />
          </button>
        ) : null}
      </div>

      <div className="index__chips" role="group" aria-label="Filter by category">
        {categories.map((category) => {
          const hidden = hiddenCategories.has(category.name);
          return (
            <button
              key={category.name}
              type="button"
              className={`chip ${hidden ? "is-off" : ""}`}
              style={{ "--chip-color": category.color } as CSSProperties}
              aria-pressed={!hidden}
              onClick={() => onToggleCategory(category.name)}
            >
              <span className="chip__dot" aria-hidden="true" />
              {category.name}
              <span className="chip__count">{category.count}</span>
            </button>
          );
        })}
        <button
          type="button"
          className={`chip chip--toggle ${hideCollected ? "is-on" : ""}`}
          aria-pressed={hideCollected}
          aria-label="Hide markers already marked as found"
          onClick={onToggleHideCollected}
        >
          Hide found
        </button>
      </div>

      {selected ? (
        <article
          className="detail"
          style={{ "--detail-color": categoryColor(selected.group ?? selected.category) } as CSSProperties}
          aria-label={`Marker details: ${selected.name}`}
        >
          <div className="detail__top">
            <span className="detail__diamond" aria-hidden="true" />
            <div>
              <p className="micro-label">{selected.group ?? selected.category}</p>
              <h3>{selected.name}</h3>
            </div>
            <button
              type="button"
              className="detail__close"
              onClick={() => onSelect(null)}
              aria-label="Close marker details"
            >
              <CloseGlyph />
            </button>
          </div>
          {selected.description ? (
            <p className="detail__description">{selected.description}</p>
          ) : null}
          <div className="detail__meta">
            <span>E {roundCoord(selected.x)}</span>
            <span>S {roundCoord(selected.y)}</span>
          </div>
          <div className="detail__actions">
            <button
              type="button"
              className="ghost-button"
              onClick={() => onFocus(selected)}
              title="Pan and zoom the map to this marker"
            >
              Show on map
            </button>
            <button
              type="button"
              className={`mark-button ${collected.has(selected.id) ? "is-logged" : ""}`}
              aria-pressed={collected.has(selected.id)}
              onClick={() => onToggleCollected(selected.id)}
            >
              {collected.has(selected.id) ? "Found ✓" : "Mark as found"}
            </button>
          </div>
        </article>
      ) : null}

      <div className="index__list" ref={listRef}>
        {markers.length === 0 ? (
          <div className="index__empty">
            <p>No marks match this filter.</p>
            <button type="button" className="ghost-button" onClick={onResetFilters}>
              Reset filters
            </button>
          </div>
        ) : (
          shown.map((marker) => {
            const isCollected = collected.has(marker.id);
            const isSelected = selected?.id === marker.id;
            return (
              <div
                key={marker.id}
                data-marker-id={marker.id}
                className={`index__item ${isSelected ? "is-selected" : ""} ${
                  isCollected ? "is-collected" : ""
                }`}
                style={{ "--item-color": categoryColor(marker.group ?? marker.category) } as CSSProperties}
              >
                <button
                  type="button"
                  className="index__main"
                  aria-pressed={isSelected}
                  onClick={() => onSelect(isSelected ? null : marker.id)}
                >
                  <span className="index__mark" aria-hidden="true">
                    {isCollected ? (
                      <span className="index__found">✓</span>
                    ) : (
                      <span className="index__diamond" />
                    )}
                  </span>
                  <span className="index__text">
                    <span className="index__name">{marker.name}</span>
                    <span className="index__sub">
                      {isCollected ? "Found · " : ""}
                      {marker.group ?? marker.category} · E {roundCoord(marker.x)} · S {roundCoord(marker.y)}
                    </span>
                  </span>
                </button>
                <button
                  type="button"
                  className="index__focus"
                  aria-label={`Show ${marker.name} on the map`}
                  title="Show on map"
                  onClick={() => onFocus(marker)}
                >
                  <svg viewBox="0 0 24 24" aria-hidden="true">
                    <circle cx="12" cy="12" r="5" />
                    <path d="M12 2.5v4M12 17.5v4M2.5 12h4M17.5 12h4" />
                  </svg>
                </button>
              </div>
            );
          })
        )}
      </div>

      {markers.length > limit ? (
        <button
          type="button"
          className="index__more ghost-button"
          onClick={() => setLimit((value) => value + PAGE)}
        >
          Load more · showing {shown.length} of {markers.length}
        </button>
      ) : null}

      <footer className="index__foot">
        <span>{sourceLabel}</span>
        <button
          type="button"
          onClick={onClearCollected}
          disabled={collected.size === 0}
          title="Remove every found mark from this browser"
        >
          Clear found marks
        </button>
      </footer>
    </section>
  );
}
