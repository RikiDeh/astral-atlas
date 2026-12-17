"""Align appsample charts to in-game HUD coordinates.

The appsample chart image pixels are linear in the decoded marker lng/lat.
They are tied to the game's HUD world coordinates by SIFT-aligning each chart
to the wuthering.gg z3 map (whose projection formulas are known from the site
config) and then refining / validating with the marker positions from both
sources.

Output: assets/appsample_cache/alignments.json
"""

from __future__ import annotations

import json
import math
from pathlib import Path

import cv2
import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "assets" / "appsample_cache"
CHARTS = CACHE / "charts"
WGG = CACHE / "wgg"

ROUTE_FOR_SLUG = {
    "main": "main",
    "tethys": "tethys-deep",
    "rinascita": "rinascita",
    "riccioli": "riccioli-island",
    "vault": "vault-underground",
    "beohr": "beohr-waters",
    "avinoleum": "avinoleum",
    "septimont": "septimont",
    "fabricatorium": "fabricatorium",
    "sanguis": "sanguis",
    "lahai": "lahai-roi",
    "roya": "roya-frostlands",
    "dimmr": "dimmr-plains",
    "mengzhou": "mengzhou",
    "simulacrum": "simulacrum-nexus",
}


def load_gray(path: Path, max_dim: int) -> tuple[np.ndarray, tuple[int, int], tuple[int, int]]:
    im = Image.open(path).convert("RGB")
    orig = im.size
    if max(im.size) > max_dim:
        scale = max_dim / max(im.size)
        im = im.resize(
            (max(1, int(im.width * scale)), max(1, int(im.height * scale))),
            Image.LANCZOS,
        )
    return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2GRAY), orig, im.size


def sift_affine(src: Path, dst: Path):
    a, oa, ra = load_gray(src, 2200)
    b, ob, rb = load_gray(dst, 2200)
    sift = cv2.SIFT_create(9000)
    ka, da = sift.detectAndCompute(a, None)
    kb, db = sift.detectAndCompute(b, None)
    if da is None or db is None:
        return None
    bf = cv2.BFMatcher()
    good = [m for m, n in bf.knnMatch(da, db, k=2) if m.distance < 0.75 * n.distance]
    if len(good) < 8:
        return None
    sp = np.float32([ka[m.queryIdx].pt for m in good]).reshape(-1, 1, 2)
    dp = np.float32([kb[m.trainIdx].pt for m in good]).reshape(-1, 1, 2)
    m, mask = cv2.estimateAffinePartial2D(sp, dp, method=cv2.RANSAC, ransacReprojThreshold=3)
    if m is None:
        return None
    inliers = int(mask.sum())
    sx = np.diag([ra[0] / oa[0], ra[1] / oa[1], 1.0])
    dx = np.diag([ob[0] / rb[0], ob[1] / rb[1], 1.0])
    a3 = np.eye(3)
    a3[:2, :] = m
    return dx @ a3 @ sx, inliers, len(good)


def wgg_points(route: str) -> np.ndarray:
    data = json.loads((WGG / "wgg_data.json").read_text())[route]
    pts = []
    for marker in data["markers"]:
        for loc in marker["locations"]:
            pts.append((loc[0] / 1e4, loc[1] / 1e4))
    return np.array(pts, dtype=float)


def nearest_distances(src: np.ndarray, dst: np.ndarray) -> np.ndarray:
    cell = 40.0
    grid: dict[tuple[int, int], list[int]] = {}
    for i, (x, y) in enumerate(dst):
        grid.setdefault((int(x // cell), int(y // cell)), []).append(i)
    out = []
    for x, y in src:
        cx, cy = int(x // cell), int(y // cell)
        best = 1e9
        for dx in (-1, 0, 1):
            for dy in (-1, 0, 1):
                for idx in grid.get((cx + dx, cy + dy), []):
                    d = math.hypot(dst[idx, 0] - x, dst[idx, 1] - y)
                    if d < best:
                        best = d
        out.append(best)
    return np.array(out)


def refine_with_markers(
    lnglat: np.ndarray,
    init_hud: np.ndarray,
    wgg: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, int]:
    """Iteratively fit lnglat -> HUD against nearest wgg markers."""
    cur = init_hud
    sol = None
    pairs = []
    for it in range(10):
        cell = 20.0
        grid: dict[tuple[int, int], list[int]] = {}
        for i, (x, y) in enumerate(wgg):
            grid.setdefault((int(x // cell), int(y // cell)), []).append(i)
        tol = 30.0 if it < 3 else (12.0 if it < 6 else 5.0)
        pairs = []
        for i, (x, y) in enumerate(cur):
            cx, cy = int(x // cell), int(y // cell)
            best, bi = 1e9, -1
            for dx in (-1, 0, 1):
                for dy in (-1, 0, 1):
                    for idx in grid.get((cx + dx, cy + dy), []):
                        d = math.hypot(wgg[idx, 0] - x, wgg[idx, 1] - y)
                        if d < best:
                            best, bi = d, idx
            if bi >= 0 and best < tol:
                pairs.append((i, bi))
        if len(pairs) < 10:
            break
        x = np.column_stack([lnglat[[p[0] for p in pairs]], np.ones(len(pairs))])
        y = wgg[[p[1] for p in pairs]]
        sol, *_ = np.linalg.lstsq(x, y, rcond=None)
        cur = np.column_stack([lnglat, np.ones(len(lnglat))]) @ sol
    if sol is None:
        raise RuntimeError("marker refinement failed")
    return sol, cur, len(pairs)


def main() -> None:
    payload = json.loads((CACHE / "markers.json").read_text())
    markers = payload["markers"]
    wgg_data = json.loads((WGG / "wgg_data.json").read_text())
    align: dict[str, object] = {}

    for slug in ROUTE_FOR_SLUG:
        meta = json.loads((CHARTS / f"{slug}_meta.json").read_text())
        route = ROUTE_FOR_SLUG[slug]
        cfg = wgg_data[route]
        coords = cfg["coords"]
        z = meta["zoom"]
        ox0, ox1, oy0, oy1 = meta["tile_bounds"]
        s_px = 256.0 * (1 << z) / 360.0

        source = f"{slug}_z3.png" if slug != "main" else "main_z3.png"
        res = sift_affine(CHARTS / f"{slug}.png", WGG / "previews" / source)
        if res is None or res[1] < 15:
            print(f"{slug:12} SIFT FAILED {res[1] if res else None}")
            continue
        m, inliers, good = res

        # chart_px -> wgg_z3_px (m) -> HUD
        k = coords["mapSize"] / 2048.0
        xoff = coords.get("xOffset", 0) / 1e4
        yoff = coords.get("yOffset", 0) / 1e4
        a = k * m[:2, :2]
        t = k * m[:2, 2] + np.array([xoff - coords["mapStartX"], yoff - coords["mapStartY"]])

        # lnglat -> chart px:
        #   local_x = lng * S ; local_y = -lat * S
        #   chart_x = local_x - ox0*256 ; chart_y = local_y + (oy1+1)*256
        ll = np.array(
            [
                (row["lng"], row["lat"])
                for row in markers
                if row["mid"] == meta["mid"]
            ],
            dtype=float,
        )
        chart = np.column_stack(
            [
                ll[:, 0] * s_px - ox0 * 256.0,
                -ll[:, 1] * s_px + (oy1 + 1) * 256.0,
            ]
        )
        hud_from_sift = chart @ a.T + t

        wgg_pts = wgg_points(route)
        d_sift = nearest_distances(hud_from_sift, wgg_pts)
        try:
            sol, _hud_fit, pairs = refine_with_markers(ll, hud_from_sift, wgg_pts)
        except RuntimeError:
            # Too few marker overlaps (sparse marker set): keep the SIFT fit.
            x = np.column_stack([ll, np.ones(len(ll))])
            sol, *_ = np.linalg.lstsq(x, hud_from_sift, rcond=None)
            pairs = 0
        # Save lnglat -> HUD affine (M 2x2 + t), chart <-> HUD derived from it.
        m_ll = sol[:2].T  # column-major 2x2: hud = lnglat @ M + t
        t_ll = sol[2]
        # lnglat -> chart is diag(s_px, -s_px) * lnglat + (ox0*256*(-1)?, ...)
        #   chart_x = lng * s_px - ox0*256
        #   chart_y = -lat * s_px + (oy1+1)*256
        # HUD = M_ll @ [lng, lat] + t_ll = M_ll @ D^-1 (chart - c0) + t_ll
        d_mat = np.diag([s_px, -s_px])
        c0 = np.array([-ox0 * 256.0, (oy1 + 1) * 256.0])
        m_chart = m_ll @ np.linalg.inv(d_mat)
        t_chart = t_ll - m_chart @ c0

        # Validate appsample markers -> chart -> HUD against wgg nearest.
        check = chart @ m_chart.T + t_chart
        d_check = nearest_distances(check, wgg_pts)

        # chart pixel scale (px per HUD unit)
        px_per_hud = float(1.0 / math.sqrt(abs(np.linalg.det(m_chart))))
        align[slug] = {
            "mid": meta["mid"],
            "label": meta["label"],
            "zoom": z,
            "tile_bounds": meta["tile_bounds"],
            "width": meta["width"],
            "height": meta["height"],
            "lnglat_to_hud": {"M": m_ll.tolist(), "t": t_ll.tolist()},
            "chart_to_hud": {"A": m_chart.tolist(), "t": t_chart.tolist()},
            "hud_to_chart": {
                "A": np.linalg.inv(m_chart).tolist(),
                "t": (-np.linalg.inv(m_chart) @ t_chart).tolist(),
            },
            "sift": {"inliers": inliers, "good": good},
            "marker_fit": {
                "pairs": pairs,
                "median": float(np.median(d_check)),
                "p90": float(np.percentile(d_check, 90)),
                "within20": float((d_check < 20).mean()),
            },
            "sift_median": float(np.median(d_sift)),
            "sift_within20": float((d_sift < 20).mean()),
            "px_per_hud": px_per_hud,
        }
        print(
            f"{slug:12} inl={inliers:5} pairs={pairs:5} "
            f"sift_med={np.median(d_sift):6.1f} fit_med={np.median(d_check):5.2f} "
            f"p90={np.percentile(d_check, 90):6.2f} within20={(d_check < 20).mean():.2f} "
            f"px/HUD={px_per_hud:.2f}",
            flush=True,
        )
    (CACHE / "alignments.json").write_text(json.dumps(align, indent=1))


if __name__ == "__main__":
    main()
