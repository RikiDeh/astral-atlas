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
memetakannya ke chart appsample yang bersih. Dot menempel di posisi asli,
bukan di screenshot. Tidak ada memory reading, DLL injection, atau input
automation.

```bash
# 1. Ambil aset (sekali; semuanya masuk folder git-ignored)
python scripts/import_kuro_assets.py --region all --workers 12   # ikon marker
python scripts/import_appsample.py                              # decode marker bundle
python scripts/fetch_appsample_tiles.py                         # tile chart appsample
python scripts/build_web_regions.py --all                       # tile WebP + marker + regions.json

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
- Koordinat sub-map bisa tumpang tindih dengan overworld (mis. Lahai Roi vs
  Frostlands Surface). Tracker mengirim semua kandidat (`matches`) dan UI hanya
  berpindah peta otomatis bila koordinat cocok ke **satu** region; bila beberapa
  layered map berbagi koordinat, peta pilihanmu yang dipertahankan.
  Untuk memaksa satu frame lewat CLI, pakai `--frame 906` (Lahai).
- Peta mengikuti daftar appsample (Huanglong, Tethys' Deep, Rinascita, ...,
  Simulacrum Nexus) dengan marker dan ikon appsample.
- Proyeksi HUD memakai affine per chart appsample; untuk chart yang punya data
  kalibrasi IMAO (`scene-calibrations.json`: Tethys, Dimmr, Lahai, Vault,
  Simulacrum), skala hasil kalibrasi in-game dilipat ke affine itu.
- Tombol peta: **Fit map** dan **Center me** (plus zoom), pemilih peta
  berkelompok, panel marker memakai istilah *found* yang konsisten, dan dot
  pemain didesain ulang (bead + reticle + pulse).
- Panel Signal menampilkan **East/South persis seperti HUD**; posisi dot
  dihitung dari affine HUD→chart di `regions.json`.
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
    ├── public/tiles/       # Generated chart tiles (git-ignored)
    ├── public/markers/     # Per-chart marker lists (git-ignored)
    └── src/                # App, map canvas, marker index, telemetry
```

## Marker Data
UI membaca katalog chart dari `web/public/regions.json`; tiap chart punya daftar
marker sendiri di `web/public/markers/<slug>.json` (ikon dari `/icons/`). Ketiganya
di-generate oleh `scripts/build_web_regions.py` dari cache appsample yang
git-ignored:

```bash
python scripts/build_web_regions.py --all
```

Format marker: array of `{ "id", "name", "category", "group", "type", "x", "y", "description", "icon" }`
dengan `x`/`y` dalam piksel chart asli (origin kiri-atas). Status collected
disimpan di browser (`localStorage`), tidak dikirim ke tracker.

Tile chart disimpan sebagai WebP (`/tiles/<slug>/{z}/{x}/{y}.webp`) supaya
ukuran katalog 15 peta turun dari ~438 MB (PNG) ke ~98 MB. Pakai
`--tile-format png` bila butuh PNG.

## Quality
```bash
.venv/bin/python -m pytest       # unit + synthetic + real-data regression (skip jika aset absen)
.venv/bin/ruff check .
cd web && npm run build          # TypeScript + Vite production build
```

## Catatan Aset & Keamanan
- Gambar peta, tile hasil generate, marker, ikon, `regions.json`, dan `config.json` **tidak di-commit** (lihat `.gitignore`). Pengguna menyediakan aset secara lokal.
- Tracker hanya membaca piksel layar lewat API OS; tidak membuka proses game, tidak membaca memori, dan tidak mengirim input.
- Proyek ini tidak berafiliasi dengan Kuro Games. Semua aset game adalah hak cipta pemiliknya.
