// Serve downloaded Kuro marker icons from the git-ignored assets tree.
//
// The icons are per-type PNGs in assets/marker_icons/ (see
// tracker/marker_catalog.py). They are game assets, so they stay out of the
// repository; the dev and preview servers expose them at /icons/<type>.png
// and the production build falls back to the drawn category sprites.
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
  return {
    name: "wuwa-marker-icons",
    configureServer(server) {
      server.middlewares.use(serveIcons);
    },
    configurePreviewServer(server) {
      server.middlewares.use(serveIcons);
    },
  };
}
