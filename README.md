# WuWa Live Interactive Map

Interactive map untuk **Wuthering Waves** dengan **live character position tracking** berbasis **Passive Screen Capture + Computer Vision (OpenCV)**.  
Dirancang agar aman dari anti-cheat (tanpa memory reading, tanpa DLL injection, tanpa input automation) dan berjalan native di **Linux (X11 & Wayland)** serta **Windows**.

## Dokumentasi
- [Product Requirements Document (PRD)](docs/PRD.md)
- [Setup & Kalibrasi](docs/SETUP.md)

## Status
- **Phase 1 (Foundation):** selesai — config tervalidasi, pipeline tile Leaflet, preprocessing peta untuk CV, test offline.
- **Phase 2 (Capture & Calibration):** selesai untuk backend `grim` (Hyprland/wlroots) + `mss` (X11/Windows) + `bettercam` (Windows, best-effort); tool kalibrasi ROI, scale manual, dan fallback 2 titik.
- **Berikutnya:** Phase 0 (dataset nyata) dan Phase 3 (CV matcher).

## Quick Start
```bash
python3 -m venv .venv
.venv/bin/pip install -e ".[dev]"

.venv/bin/python scripts/capture_test.py --list
.venv/bin/python scripts/calibrate_roi.py
.venv/bin/python scripts/capture_test.py
```
Detail lengkap (termasuk Windows/X11, tile map, dan kalibrasi skala) ada di [docs/SETUP.md](docs/SETUP.md).

## Struktur Project
```text
wuwa-live-map/
├── docs/
│   ├── PRD.md              # Product Requirements Document
│   └── SETUP.md            # Setup, kalibrasi, dan troubleshooting
├── scripts/                # CLI: capture test, kalibrasi, tile, preprocessing
├── tracker/                # Python tracker agent
│   ├── capture/            # Passive capture backends (grim/mss/bettercam/portal)
│   ├── cv/                 # (Phase 3) matching engine & stability filters
│   ├── calibration.py      # ROI picker & two-point scale math
│   ├── config.py           # Config schema + calibration binding
│   ├── geometry.py         # Region/Size value objects
│   ├── preprocess.py       # Shared grayscale/CLAHE/edge pipeline
│   └── tiles.py            # Leaflet tile pyramid generator
├── tests/                  # Offline unit & synthetic pipeline tests
└── web/                    # (Phase 4) React + TypeScript + Leaflet map UI
```

## Catatan Aset
Gambar peta, tile hasil generate, screenshot, dan `config.json` **tidak di-commit** (lihat `.gitignore`). Pengguna menyediakan gambar peta secara lokal; repo hanya berisi pipeline untuk mengolahnya.
