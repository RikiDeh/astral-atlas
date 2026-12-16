# WuWa Live Interactive Map

Interactive map untuk **Wuthering Waves** dengan **live character position tracking** berbasis **Passive Screen Capture + Computer Vision (OpenCV)**.  
Dirancang agar aman dari anti-cheat (tanpa memory reading, tanpa DLL injection, tanpa input automation) dan berjalan native di **Linux (X11 & Wayland)** serta **Windows**.

## Dokumentasi
- [Product Requirements Document (PRD)](docs/PRD.md)
- [Setup, Kalibrasi & Troubleshooting](docs/SETUP.md)

## Status
- **Phase 0 (Data & Feasibility):** selesai pada aset nyata 1920×1080. Masked `TM_CCOEFF_NORMED` (skala `1.640`) menemukan karakter di `(1024, 750)`, skor `0.640`; ORB global search diuji dan ditolak karena estimasi center meleset.
- **Phase 1 (Foundation):** selesai — config tervalidasi, pipeline tile Leaflet, preprocessing peta untuk CV, test offline.
- **Phase 2 (Capture & Calibration):** selesai untuk `grim` (Hyprland/wlroots), `mss` (X11/Windows), dan `portal` (window capture via PipeWire, opt-in); `bettercam` best-effort; kalibrasi ROI + skala manual/dua titik.
- **Phase 3 (CV Engine):** selesai — coarse-to-fine masked template matching, donut mask, bounded local tracking, state machine (`LOCKED`, `SEARCHING`, `PAUSED`, `LOST_LOCK`), jump gate + EMA.
- **Phase 4 (WebSocket + Web UI):** selesai — bridge `~5 Hz`, runner capture→CV→WS, UI React + Leaflet `CRS.Simple` dengan live pin, status, auto-follow, layer marker, filter kategori, dan log collected di `localStorage`.
- **Phase 5 (Live Tuning):** berikutnya — uji langsung di game, validasi teleport/area gua, frame-diff skip, profiling CPU, serta pengujian Windows/X11.

**Baseline terukur (1 frame):** global `31.8 ms`, lokal `25.5 ms`, confidence `0.640`, threshold lock `0.530`.

## Quick Start
```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"

# 1. Kalibrasi ROI minimap (sekali per resolusi)
python scripts/calibrate_roi.py --scale-ratio 1.640

# 2. Siapkan peta lokal + tile UI (aset tidak di-commit)
python scripts/generate_tiles.py ~/maps/jinzhou.png -o web/public/tiles --clean

# 3. Jalankan tracker (capture pasif -> CV -> WebSocket)
python scripts/run_tracker.py --map ~/maps/jinzhou.png

# Opsional: tangkap window game saja (tetap jalan saat pindah workspace)
python scripts/run_tracker.py --backend portal --map ~/maps/jinzhou.png

# 4. Buka UI di terminal lain
cd web
npm install
npm run dev
```

Buka `http://localhost:5173`. WebSocket default `ws://127.0.0.1:8765`; UI bisa diarahkan ke endpoint lain lewat query string, mis. `http://localhost:5173/?ws=ws://192.168.1.20:8765`.

### Mode replay / probe (tanpa game)
```bash
# Replay satu screenshot lewat pipeline lengkap
python scripts/run_tracker.py --source image --image assets/sample_screen.png \
  --map assets/sample_map_zoom_in.png

# Probe matcher + debug overlay
python scripts/match_probe.py --scale 1.64 --debug-out /tmp/match.png
```

### Opsi capture
- `--backend portal` menangkap window game via xdg-desktop-portal + PipeWire. Dialog Share muncul saat pertama kali; pilih window Wuthering Waves dan centang **Remember this choice** agar run berikutnya tidak bertanya lagi. Butuh system Python dengan `dbus`/PyGObject dan GStreamer `pipewiresrc`.
- `--output NAMA_MONITOR` memilih monitor untuk backend `grim`.
- `capture.backend` di `config.json` bisa diisi `grim`, `portal`, `mss`, `bettercam`, atau `auto`.

### Opsi server
- `--host 0.0.0.0` membuka WebSocket ke LAN; lakukan hanya di jaringan tepercaya (bridge tidak punya autentikasi).
- `--fps 5`, `--port 8765`, `--no-server`, `--loops N`, dan `--duration S` tersedia untuk pengujian.
- `capture.backend`, `server.host`, dan parameter `tracking` dapat diatur di `config.json`.

## Live map berbasis koordinat (mode utama)

Mode ini membaca teks koordinat `X,Y,Z` di kiri-bawah HUD (passive OCR) lalu
memetakannya ke peta region Kuro yang bersih. Dot menempel di posisi asli,
bukan di screenshot. Tidak ada memory reading, DLL injection, atau input
automation.

```bash
# 1. Ambil aset peta + marker Kuro (sekali; masuk assets/ yang git-ignored)
python scripts/import_kuro_assets.py --region all --workers 12
python scripts/build_web_regions.py --all

# 2. Ambil model OCR koordinat 1 MB (sekali; GPL-3.0, tidak di-commit)
python scripts/fetch_ctc_model.py

# 3. Jalankan UI (dev server)
cd web && npm install && npm run dev
```

Tracker bisa dinyalakan dari UI: panel **Capture process** punya tombol
**Start tracker** / **Stop tracker** beserta status (off, menunggu pilihan
window, on air). Kalau lebih suka lewat terminal:
`python scripts/run_coord_tracker.py --backend portal --fps 2`. Window capture
tetap jalan saat pindah workspace.

- Model CTC membaca ~1 ms/frame (jauh lebih ringan dari OCR umum). `--reader rapid`
  memakai RapidOCR sebagai fallback bila model belum diunduh.
- Dialog share screen milik sistem (xdg-desktop-portal) tidak bisa digambar di
  dalam halaman. Di Hyprland dialog itu otomatis dipindah ke workspace aktif;
  kalau masih tidak terlihat, klik **Bring picker to this workspace** di panel
  capture, lalu pilih window **Wuthering Waves** (bukan Steam).
- `--fps 2` sudah cukup dan ramah PC lemah; gerak dot di UI tetap halus.
- `--debug` menampilkan teks yang terbaca. Uji offline:
  `python scripts/run_coord_tracker.py --image assets/sample_screen.png --once --no-server --debug`.
- Peta besar sudah menyatu: **Huanglong** (Jinzhou + Mengzhou) dan **Rinascita**
  (Ragunna + Septimont) masing-masing satu kanvas; peta layered seperti **Lahai
  Roi** tetap terpisah dan tersusun rapi di pemilih peta berdasarkan wilayah.
- Koordinat sub-map bisa tumpang tindih dengan overworld (mis. Lahai Roi vs
  Frostlands Surface). Selain mengirim semua kandidat (`matches`), tracker
  membaca **minimap HUD** untuk mengenali scene yang sedang aktif; setelah
  yakin, peta di UI berpindah otomatis dan hanya satu dot yang tampil.
  `--no-scene` mematikan deteksi ini, `--frame 906` memaksa scene Lahai.
- Saat koordinat cocok ke beberapa layered map, panel Signal menampilkan baris
  **Layer** berisi nama scene yang terdeteksi (mis. *Lahai Roi*), jadi terlihat
  kapan peta berpindah sendiri.
- Tombol peta: **Fit map** dan **Center me** (plus zoom), pemilih peta
  berkelompok, panel marker memakai istilah *found* yang konsisten, dan dot
  pemain didesain ulang (bead + reticle + pulse).
- Panel Signal menampilkan **East/South persis seperti HUD**; posisi dot tetap
  dihitung dengan proyeksi tile Kuro.
- Troubleshooting lengkap: `docs/SETUP.md` bagian **Live map koordinat**.

## Struktur Project
```text
wuwa-live-map/
├── docs/
│   ├── PRD.md              # Product Requirements Document
│   └── SETUP.md            # Setup, kalibrasi, dan troubleshooting
├── scripts/                # CLI: capture, kalibrasi, tile, probe, runner
├── tracker/                # Python tracker agent
│   ├── capture/            # Passive capture backends (grim/mss/bettercam/portal)
│   ├── cv/                 # Matcher, donut mask, stability/state machine
│   ├── calibration.py      # ROI picker & two-point scale math
│   ├── config.py           # Config schema + calibration binding
│   ├── geometry.py         # Region/Size value objects
│   ├── preprocess.py       # Shared grayscale/CLAHE/edge pipeline
│   ├── server.py           # Local WebSocket bridge
│   └── tiles.py            # Leaflet tile pyramid generator
├── tests/                  # Offline unit, synthetic CV, real-data regression
└── web/                    # React + TypeScript + Leaflet map UI
    ├── public/tiles/       # Generated map tiles (git-ignored)
    ├── public/markers.example.json
    └── src/                # App, map canvas, marker index, telemetry
```

## Marker Data
UI membaca `web/public/markers.json` (git-ignored). Jika belum ada, UI memakai `web/public/markers.example.json` sebagai demo.

```bash
cp web/public/markers.example.json web/public/markers.json
```

Format: array of `{ "id", "name", "category", "x", "y", "description"? }` dengan `x`/`y` dalam piksel peta asli (origin kiri-atas). Marker juga boleh dibungkus `{ "markers": [...] }`. Status collected disimpan di browser (`localStorage`), tidak dikirim ke tracker.

## Quality
```bash
.venv/bin/python -m pytest       # unit + synthetic + real-data regression (skip jika aset absen)
.venv/bin/ruff check .
cd web && npm run build          # TypeScript + Vite production build
```

## Catatan Aset & Keamanan
- Gambar peta, tile hasil generate, screenshot, `markers.json`, dan `config.json` **tidak di-commit** (lihat `.gitignore`). Pengguna menyediakan gambar peta secara lokal.
- Tracker hanya membaca piksel layar lewat API OS; tidak membuka proses game, tidak membaca memori, dan tidak mengirim input.
- Proyek ini tidak berafiliasi dengan Kuro Games. Semua aset game adalah hak cipta pemiliknya.
