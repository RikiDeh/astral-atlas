"""Align appsample charts to in-game HUD coordinates via the legacy region maps.

The appsample chart art is matched (SIFT) against our existing Kuro region
images, which are already in the authoritative game projection
(``game_to_pixel``: 850 world units per 1024 px, y down).  The chart -> region
pixel affine therefore converts to chart -> HUD analytically.

Output: assets/appsample_cache/alignments_regions.json
"""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any

import cv2
import numpy as np
from PIL import Image

Image.MAX_IMAGE_PIXELS = None

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / "assets" / "appsample_cache"
CHARTS = CACHE / "charts"
MAPS = ROOT / "assets" / "maps"

REFERENCE_REGION = {
    "main": "jinzhou",
    "tethys": "tethys",
    "rinascita": "laguna",
    "riccioli": "laguna",
    "vault": "lowervault",
    "beohr": "laguna",
    "avinoleum": "avinoleum",
    "septimont": "qiqiu",
    "fabricatorium": "fabricatorium",
    "sanguis": "qiqiu",
    "lahai": "lahai",
    "roya": "roysurface",
    "dimmr": "darkplain",
    "mengzhou": "mengzhou",
    "simulacrum": "mengshutianluo",
}


def load_gray(path: Path, max_dim: int):
    im = Image.open(path).convert("RGB")
    orig = im.size
    if max(im.size) > max_dim:
        scale = max_dim / max(im.size)
        im = im.resize(
            (max(1, int(im.width * scale)), max(1, int(im.height * scale))),
            Image.LANCZOS,
        )
    return cv2.cvtColor(np.array(im), cv2.COLOR_RGB2GRAY), orig, im.size


def sift_affine(src: Path, dst: Path, max_dim: int = 2600):
    a, oa, ra = load_gray(src, max_dim)
    b, ob, rb = load_gray(dst, max_dim)
    sift = cv2.SIFT_create(10000)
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
    # Full affine first; fall back to similarity if it degenerates.
    m, mask = cv2.estimateAffine2D(
        sp, dp, method=cv2.RANSAC, ransacReprojThreshold=2.5, maxIters=8000, confidence=0.999
    )
    if m is None:
        m, mask = cv2.estimateAffinePartial2D(
            sp, dp, method=cv2.RANSAC, ransacReprojThreshold=3.0
        )
    if m is None:
        return None
    inliers = int(mask.sum())
    sx = np.diag([ra[0] / oa[0], ra[1] / oa[1], 1.0])
    dx = np.diag([ob[0] / rb[0], ob[1] / rb[1], 1.0])
    a3 = np.eye(3)
    a3[:2, :] = m
    return dx @ a3 @ sx, inliers, len(good)


def main() -> None:
    import sys

    sys.path.insert(0, str(ROOT))
    from tracker.coordinates import RegionMeta

    # alignments.json is an optional cross-check from the wuthering.gg SIFT
    # pass (scripts/align_appsample.py). It needs wgg_data.json, which is not
    # derived by the public updater, so a fresh checkout may not have it; the
    # region alignment below only needs the charts and the Kuro reference maps.
    wgg_path = CACHE / "alignments.json"
    wgg: dict[str, Any] = {}
    if wgg_path.is_file():
        try:
            loaded = json.loads(wgg_path.read_text(encoding="utf-8"))
            if isinstance(loaded, dict):
                wgg = loaded
        except (ValueError, OSError):
            wgg = {}
    out: dict[str, object] = {}
    for slug, region in REFERENCE_REGION.items():
        meta = RegionMeta.from_file(MAPS / f"{region}_meta.json")
        res = sift_affine(CHARTS / f"{slug}.png", MAPS / f"{region}.png")
        if res is None:
            print(f"{slug:12} FAILED")
            continue
        m, inliers, good = res
        chart_meta = json.loads((CHARTS / f"{slug}_meta.json").read_text())
        k = 850.0 / 1024.0
        a = k * m[:2, :2]
        t = k * m[:2, 2] + np.array(
            [(meta.min_x - 1) * 850.0, -meta.max_y * 850.0]
        )
        width = chart_meta["width"]
        height = chart_meta["height"]
        corners = np.array([[0, 0], [width, 0], [0, height], [width, height]], float)
        p = corners @ a.T + t
        diff_max = None
        if slug in wgg:
            wA = np.array(wgg[slug]["chart_to_hud"]["A"])
            wt = np.array(wgg[slug]["chart_to_hud"]["t"])
            q = corners @ wA.T + wt
            diff = np.hypot(*(p - q).T)
            diff_max = float(diff.max())
        out[slug] = {
            "mid": chart_meta["mid"],
            "reference_region": region,
            "zoom": chart_meta["zoom"],
            "tile_bounds": chart_meta["tile_bounds"],
            "width": width,
            "height": height,
            "chart_to_hud": {"A": a.tolist(), "t": t.tolist()},
            "hud_to_chart": {
                "A": np.linalg.inv(a).tolist(),
                "t": (-np.linalg.inv(a) @ t).tolist(),
            },
            "sift": {"inliers": inliers, "good": good},
            "wgg_corner_diff_hud": diff_max,
        }
        print(
            f"{slug:12} ref={region:14} inl={inliers:5} good={good:5} "
            f"px/HUD={1/np.sqrt(abs(np.linalg.det(a))):.3f} "
            f"wgg_corner_diff={diff_max if diff_max is None else round(diff_max, 1)}",
            flush=True,
        )
    (CACHE / "alignments_regions.json").write_text(json.dumps(out, indent=1))


if __name__ == "__main__":
    main()
