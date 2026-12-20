/** Crisp marker sprites for Canvas rendering.

Two sources, in order of preference:

1. The original Kuro icon for the marker's type (``/icons/<type>.png``),
   served by the dev/preview server from the git-ignored assets tree.
2. A drawn fallback per category, so the map still reads on a production
   build where the game assets are not bundled.

Every sprite is rasterized once into an ``HTMLImageElement`` and cached by
``type``/``category`` so a map with thousands of marks stays cheap.
 */

export interface SpriteSet {
  normal: HTMLImageElement;
  collected: HTMLImageElement;
  selected: HTMLImageElement;
}

const CATEGORY_META: Record<string, { fill: string; glyph: string }> = {
  Waypoint: {
    fill: "#38bdf8",
    // 4-point beacon diamond
    glyph: '<path d="M12 3.5 15 9l5.5 3-5.5 3-3 5.5L9 15l-5.5-3L9 9Z" fill="#ffffff"/>',
  },
  Chest: {
    fill: "#f59e0b",
    // Treasure chest box
    glyph:
      '<rect x="5.5" y="7.5" width="13" height="10" rx="2" fill="none" stroke="#ffffff" stroke-width="1.9"/>' +
      '<path d="M5.5 11.5h13M10.5 11.5v2.5h3v-2.5" stroke="#ffffff" stroke-width="1.8" stroke-linecap="round" fill="none"/>',
  },
  Echo: {
    fill: "#a855f7",
    // Echo ring + core
    glyph:
      '<circle cx="12" cy="12" r="5.5" fill="none" stroke="#ffffff" stroke-width="1.9"/>' +
      '<circle cx="12" cy="12" r="2.2" fill="#ffffff"/>',
  },
  Puzzle: {
    fill: "#60a5fa",
    // Mechanism / diamond cube
    glyph:
      '<path d="M12 4.5 18.5 8.2v7.6L12 19.5l-6.5-3.7V8.2Z" fill="none" stroke="#ffffff" stroke-width="1.8"/>' +
      '<circle cx="12" cy="12" r="1.8" fill="#ffffff"/>',
  },
  Quest: {
    fill: "#fb7185",
    // Exclamation mark
    glyph:
      '<path d="M12 6.5v6.5" stroke="#ffffff" stroke-width="2.3" stroke-linecap="round"/>' +
      '<circle cx="12" cy="16.5" r="1.35" fill="#ffffff"/>',
  },
  Resource: {
    fill: "#34d399",
    // Leaf / crystal
    glyph:
      '<path d="M17.5 6.5C11.5 6.5 7 10.5 7 16.5c6 0 10.5-4.5 10.5-10Z" fill="none" stroke="#ffffff" stroke-width="1.8" stroke-linejoin="round"/>',
  },
  Other: {
    fill: "#94a3b8",
    // Pin dot
    glyph:
      '<circle cx="12" cy="11" r="3.2" fill="none" stroke="#ffffff" stroke-width="1.9"/>' +
      '<path d="M12 14.5v3.5" stroke="#ffffff" stroke-width="1.9" stroke-linecap="round"/>',
  },
};

function makeSvgImage(svg: string): HTMLImageElement {
  const img = new Image();
  img.src = `data:image/svg+xml;utf8,${encodeURIComponent(svg)}`;
  return img;
}

function buildFallbackSet(category: string, onLoad: () => void): SpriteSet {
  const meta = CATEGORY_META[category] ?? CATEGORY_META.Other;

  const render = (bg: string, stroke: string, strokeWidth: number, opacity: number) => {
    const svg = `<svg xmlns="http://www.w3.org/2000/svg" width="48" height="48" viewBox="0 0 24 24" opacity="${opacity}">
      <circle cx="12" cy="12" r="10.2" fill="${bg}" stroke="${stroke}" stroke-width="${strokeWidth}"/>
      ${meta.glyph}
    </svg>`;
    const img = makeSvgImage(svg);
    img.onload = onLoad;
    return img;
  };

  return {
    normal: render(meta.fill, "#0b131c", 1.8, 0.96),
    collected: render("#3b4754", "#1b242e", 1.4, 0.48),
    selected: render(meta.fill, "#ffffff", 2.4, 1),
  };
}

const iconCache = new Map<string, HTMLImageElement>();
const fallbackCache = new Map<string, SpriteSet>();
const failedIcons = new Set<string>();
const watchedIcons = new Set<string>();

/**
 * Return the cached Kuro icon when it is ready, ``null`` while it loads or
 * when it cannot be fetched (so callers keep the category fallback).
 */
function loadIcon(src: string, onLoad: () => void): HTMLImageElement | null {
  if (failedIcons.has(src)) return null;
  let image = iconCache.get(src);
  if (!image) {
    image = new Image();
    image.src = src;
    iconCache.set(src, image);
  }
  if (image.complete) {
    if (image.naturalWidth > 0) return image;
    // A 404 / broken image reports complete with naturalWidth 0. Remember it
    // so every marker of this type uses its drawn category sprite instead of
    // rendering nothing.
    failedIcons.add(src);
    return null;
  }
  if (!watchedIcons.has(src)) {
    watchedIcons.add(src);
    const settle = () => {
      if (image.naturalWidth === 0) failedIcons.add(src);
      onLoad();
    };
    image.addEventListener("load", settle, { once: true });
    image.addEventListener("error", settle, { once: true });
  }
  return null;
}

/**
 * Sprite set for one marker. ``type``/``icon`` come from the marker payload;
 * when the original icon is available it is used for the normal and selected
 * states while found marks stay dimmed. Missing or still-loading icons fall
 * back to the drawn category sprite.
 */
export function getMarkerSprites(
  marker: { type?: string; icon?: string; category: string },
  onLoad: () => void,
): SpriteSet {
  const fallbackKey = marker.category;
  let fallback = fallbackCache.get(fallbackKey);
  if (!fallback) {
    fallback = buildFallbackSet(marker.category, onLoad);
    fallbackCache.set(fallbackKey, fallback);
  }
  if (!marker.icon) return fallback;

  // The appsample CDN serves one icon per marker type; older catalogs stored
  // a "<type>-pin" name, so fall back to the bare type when that file 404s.
  const candidates = [`/${marker.icon}`];
  if (marker.type && marker.icon !== `icons/${marker.type}.png`) {
    candidates.push(`/icons/${marker.type}.png`);
  }
  let icon: HTMLImageElement | null = null;
  for (const source of candidates) {
    icon = loadIcon(source, onLoad);
    if (icon !== null) break;
  }
  if (icon === null) return fallback;
  return {
    normal: icon,
    collected: fallback.collected,
    selected: icon,
  };
}
