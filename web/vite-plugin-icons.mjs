// Serve downloaded Kuro marker icons from the git-ignored assets tree.
//
// The icons are per-type PNGs in assets/marker_icons/ (see
// tracker/marker_catalog.py). They are game assets, so they stay out of the
// repository; the dev and preview servers expose them at /icons/<type>.png
// and a production build copies them into dist/icons/ when present, with the
// drawn category sprites as the fallback when they are missing.
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath } from "node:url";

const WEB_ROOT = path.dirname(fileURLToPath(import.meta.url));
const ICONS_DIR = path.resolve(WEB_ROOT, "..", "assets", "marker_icons");

const MIME = {
  ".png": "image/png",
  ".webp": "image/webp",
  ".svg": "image/svg+xml",
};

function serveIcons(req, res, next) {
  const pathname = (req.url || "").split("?")[0];
  if (!pathname.startsWith("/icons/")) return next();
  // Type ids can contain dots (``xx·hwx``), so the URL is percent-encoded;
  // decode before touching the filesystem.
  let name;
  try {
    name = path.basename(decodeURIComponent(pathname.slice("/icons/".length)));
  } catch {
    res.statusCode = 400;
    res.end();
    return;
  }
  const file = path.join(ICONS_DIR, name);
  const ext = path.extname(file).toLowerCase();
  if (!name || !MIME[ext] || !file.startsWith(ICONS_DIR + path.sep)) {
    res.statusCode = 404;
    res.end();
    return;
  }
  fs.readFile(file, (error, data) => {
    if (error) {
      res.statusCode = 404;
      res.end();
      return;
    }
    res.setHeader("Content-Type", MIME[ext]);
    res.setHeader("Cache-Control", "public, max-age=86400");
    res.end(data);
  });
}

export default function markerIconsPlugin() {
  let isBuild = false;
  let outDir = path.resolve(WEB_ROOT, "dist");
  return {
    name: "wuwa-marker-icons",
    configResolved(config) {
      isBuild = config.command === "build";
      outDir = path.resolve(config.root, config.build.outDir);
    },
    configureServer(server) {
      server.middlewares.use(serveIcons);
    },
    configurePreviewServer(server) {
      server.middlewares.use(serveIcons);
    },
    closeBundle() {
      // Static deployments do not run the dev/preview middleware, so ship the
      // downloaded icons next to the bundle when the local assets exist.
      if (!isBuild || !fs.existsSync(ICONS_DIR)) return;
      const target = path.join(outDir, "icons");
      fs.mkdirSync(target, { recursive: true });
      for (const entry of fs.readdirSync(ICONS_DIR)) {
        if (!entry.toLowerCase().endsWith(".png")) continue;
        fs.copyFileSync(path.join(ICONS_DIR, entry), path.join(target, entry));
      }
    },
  };
}
