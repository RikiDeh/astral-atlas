# WuWa Live Interactive Map

Interactive map untuk **Wuthering Waves** dengan **live character position tracking** berbasis **Passive Screen Capture + Computer Vision (OpenCV)**.  
Dirancang agar aman dari anti-cheat (tanpa memory reading, tanpa DLL injection, tanpa input automation) dan berjalan native di **Linux (X11 & Wayland)** serta **Windows**.

> **Prinsip portabilitas:** mesin dev (CachyOS + Hyprland) hanya referensi pengujian, bukan batasan produk. Fitur yang sama — hotkey global, overlay mini-map + click-through, capture/OCR, launcher — harus bisa dipakai di distro Linux apa pun, WM/compositor apa pun (Hyprland, Sway, GNOME, KDE, X11), dan Windows 10/11, **tanpa pengguna mengedit config WM/compositor/OS**. Backend khusus platform dipilih otomatis dengan fallback dan statusnya terlihat di UI/`--doctor`. Rincian desain, matriks paritas, dan celah saat ini: [`docs/PORTABILITY.md`](docs/PORTABILITY.md).

## Dokumentasi
- [Instalasi Linux untuk pengguna (arsip rilis)](docs/INSTALL.md)
- [Product Requirements Document (PRD)](docs/PRD.md)
- [Portabilitas Lintas Platform (desain, matriks & celah)](docs/PORTABILITY.md)
- [Setup, Kalibrasi & Troubleshooting](docs/SETUP.md)
- [Aset, Update & Lisensi](docs/ASSETS.md)
- [Changelog](CHANGELOG.md)
- [Third-party notices](THIRD_PARTY_NOTICES.md)

## Status
- **Rilis 0.8.0 (publik):** marker *found* sinkron dua arah antara peta utama dan overlay mini-map (`collected.json` + SSE, bertahan setelah restart), overlay menutup bersama jendela utama, overlay mengikuti pemain lintas chart dengan ikon asli yang mengecil saat zoom out, aksi menu **Open Mini-map Overlay**, dan simulator tracker offline. Rincian: [`CHANGELOG.md`](CHANGELOG.md).
- **Phase 0–4:** selesai — capture pasif, kalibrasi, CV engine, WebSocket bridge, dan web UI Leaflet.
- **Phase 5 (mode OCR koordinat):** selesai — HUD `X,Y,Z` dibaca model CTC 1 MB, dipetakan ke 15 chart appsample dengan affine terkalibrasi; 15.547 marker + ikon appsample.
- **Phase 6 (aplikasi desktop):** berjalan — `scripts/run_desktop.py` membungkus UI di jendela native (pywebview, tanpa browser), kontrol tracker lewat API loopback yang sama dengan dev server, tile WebP (438 MB → 98 MB), dan backend capture `auto` (default platform; portal opt-in) sehingga Windows/X11 ikut jalan. `localStorage` bertahan antar-launch (port UI stabil + storage persisten).
- **Phase 7 (selesai, kecuali uji live Windows):**
  - **Launcher Linux + ikon Astral Atlas:** `scripts/install_launcher.py` memasang `.desktop` + ikon hicolor 16–512 px/SVG ke `~/.local/share`, sehingga aplikasi bisa dibuka dari menu/rofi tanpa terminal; `--uninstall` menghapusnya.
  - **Bundle Linux onedir (PyInstaller):** `scripts/build_bundle.py` membangun `dist/AstralAtlas/` (510 MB / 536 MB blok disk) berisi UI `web/dist`, model CTC 1 MB, manifest/mask chart, dan helper portal; tanpa `assets/maps`, cache chart appsample, atau RapidOCR. Diuji dari salinan `/tmp`: `--help`, `--run-tracker --help`, HTTP headless (15 region, marker, tile WebP, ikon), OCR offline -> `LOCKED mengzhou`, jendela WebKitGTK terbuka, dan backend `mss` start.
  - **X11 `mss` live:** diuji di sesi X11 nyata (Xwayland rootful + jendela GTK): `capture_test.py --backend mss` menangkap frame 1828×513 dalam 2,5–6 ms, dan `--output <nama-monitor>` memilih monitor.
  - **Multi-monitor live:** dengan output virtual Hyprland kedua, `game_visible` mendeteksi game di monitor lain, `grim`/`mss` berpindah monitor (`select_output`), dan OCR mengikuti resolusi monitor baru.
  - **Overlay mini-map always-on-top (opsional):** `--overlay` atau tombol **Show overlay** di panel kiri membuka mini-map 360×400 (frameless) di kanan-atas monitor game yang mengikuti pemain: chart pindah otomatis, peta berpusat pada posisi live, marker viewport + ikon asli + live pin, drag/pan/zoom/resize, bar state/koordinat/confidence. Di Hyprland otomatis di-float/di-pin di atas game, dan mode **click-through** meneruskan input ke game. Di X11/Windows posisi memakai `window.move` + keep-above (click-through Windows `WS_EX_LAYERED | WS_EX_TRANSPARENT`, sudah ada di kode + unit test); di Wayland non-Hyprland overlay memakai posisi default dan `status.placement: "default"` dilaporkan jujur di UI. Belum diuji live di Windows/X11 desktop nyata (lihat [`docs/PORTABILITY.md`](docs/PORTABILITY.md)). `?overlay=1` merender mini-map itu.
  - **Ultrawide:** HUD di layar 21:9/32:9 terbaca baik saat game full-width maupun pillarbox 16:9/16:10/4:3 (band HUD melebar dan reader memindai offset pillarbox).
  - **Hotkey global & quick-mark:** tombol `Q` menandai/membatalkan marker terdekat dari posisi live (radius mengikuti lebar chart) dengan toast singkat. Hotkey global lintas platform tanpa edit config: `Alt + Q` quick-mark, `Alt + M` toggle overlay, `Alt + C` toggle click-through, **bisa diubah dari panel HUD overlay** dan tersimpan di data aplikasi. Backend dipilih otomatis dengan fallback berlapis: Linux evdev pasif `/dev/input` (tanpa grab, diuji live), X11 XRecord → `XGrabKey`, Wayland portal `GlobalShortcuts`, Hyprland bind runtime non-consuming via `hyprctl eval` (fast-path, dibersihkan saat keluar), Windows Raw Input → `RegisterHotKey`. Backend aktif, hotkey terdaftar, dan alasan fallback/bentrok tampil di panel overlay dan `--doctor`; `--no-hotkeys` mematikan hotkey global.
  - **Alur update aset + lisensi:** `scripts/update_appsample_assets.py` menyegarkan metadata appsample dari sumber publik dan bisa menjalankan seluruh pipeline; rincian sumber/lisensi ada di `docs/ASSETS.md`.
  - **Distribusi Linux (siap dipakai orang lain):** `scripts/build_release.py`
    membangun bundle portabel di Debian 12 (glibc 2.36, CPython 3.11) lalu
    mengemasnya menjadi `astral-atlas-0.8.0-linux-x86_64.tar.gz` (+ `.sha256`,
    ~199 MB) berisi `AstralAtlas/`, `install.sh`, ikon, README, `VERSION`, dan
    `MIN_GLIBC`. Bila build jatuh ke `--host-fallback`, `MIN_GLIBC` dan README
    melaporkan glibc host yang sebenarnya lewat `_internal/build-info.json`
    (bukan janji 2.36 tetap).
    `packaging/install.sh` memasang tanpa root ke `~/.local/opt/astral-atlas`,
    wrapper `~/.local/bin/astral-atlas`, `.desktop`, dan ikon hicolor; upgrade
    mempertahankan data di `~/.local/share/astral-atlas`, `--uninstall`/`--purge`
    tersedia. `AstralAtlas --doctor` memeriksa sesi, capture, jendela, browser
    cadangan, dan aset dengan hint paket per distro. `--browser` menjadi fallback
    eksplisit, dan bila `gi` tidak cocok dengan Python bundle, jendela native
    (termasuk overlay HUD) dibuka lewat `tracker/window_helper.py` dengan
    `python3` sistem. Bug `LD_LIBRARY_PATH` bundle yang bocor ke
    `hyprctl`/`grim`/`xdg-open`/system Python sudah diperbaiki
    (`tracker/paths.py:system_env`). Kode berlisensi MIT (`LICENSE`); CI +
    rilis GitHub ada di `.github/workflows/`. Panduan pengguna:
    `docs/INSTALL.md`.
  - **Windows:** backend `bettercam`/`mss`, hotkey Raw Input/`RegisterHotKey`, deteksi `EnumWindows`/`EnumDisplayMonitors`, penempatan/pin + click-through + DPI Per-Monitor-V2 overlay, spec bundle + `--windows-zip` (`packaging/README-WINDOWS.txt`), dan workflow `release-windows.yml` sudah ada di kode + unit test. CI `windows-latest` ikut menjalankan `ruff` + `pytest`. Live test Windows (termasuk build `.exe` nyata dan DPI 125%/150%) tetap ditunda karena tidak ada mesin Windows.

**Anggaran CPU (terukur, 1 thread OpenCV):** OCR CTC ~4 ms/frame; idle server desktop ~0.2 ms/3 s.

## Quick Start

### Aplikasi desktop (tanpa browser)

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev,desktop]"

# 1. Ambil aset (sekali; semuanya git-ignored)
python scripts/import_kuro_assets.py --region all --workers 12   # ikon marker
python scripts/update_appsample_assets.py --run                 # metadata + pipeline appsample
python scripts/fetch_ctc_model.py                               # model OCR 1 MB

# 2. Build UI sekali, jalankan aplikasinya, lalu pasang launcher menu/rofi
cd web && npm install && npm run build && cd ..
python scripts/run_desktop.py
python scripts/install_launcher.py     # .desktop + ikon; --uninstall untuk menghapus
```

Setelah patch game, cukup jalankan ulang
`python scripts/update_appsample_assets.py --run` lalu `cd web && npm run build`.
Detail sumber data, langkah manual, dan lisensi: `docs/ASSETS.md`.

`run_desktop.py` menyajikan `web/dist` di `127.0.0.1` (port tetap 17500) lalu
membuka jendela native: WebKitGTK di Linux, WebView2 di Windows, WKWebView di
macOS. Tombol **Start tracker** di panel *Capture process* langsung menyalakan
tracker; tidak perlu terminal kedua.

### Linux untuk pengguna (arsip rilis, tanpa repo/venv)

```bash
sha256sum -c astral-atlas-0.8.0-linux-x86_64.tar.gz.sha256
tar -xzf astral-atlas-0.8.0-linux-x86_64.tar.gz
cd astral-atlas-0.8.0-linux-x86_64
./install.sh                     # ke ~/.local/opt/astral-atlas + menu aplikasi
astral-atlas --doctor            # cek dependensi sistem & aset
astral-atlas                     # buka jendela native
astral-atlas --overlay           # langsung dengan mini-map (atau aksi menu "Open Mini-map Overlay")
```

Panduan lengkap (paket per distro, fallback browser, uninstall, troubleshooting):
[`docs/INSTALL.md`](docs/INSTALL.md).

### Launcher Linux & bundle onedir (dari source)

```bash
# Launcher menu aplikasi/rofi (membangun web/dist bila belum ada)
python scripts/install_launcher.py
python scripts/install_launcher.py --uninstall

# Bundle onedir (butuh ekstra bundle: PyInstaller)
pip install -e ".[dev,desktop,bundle]"
python scripts/build_bundle.py             # -> dist/AstralAtlas/ (git-ignored)
./dist/AstralAtlas/AstralAtlas --doctor

# Arsip rilis portabel (default: build di container Debian 12 via Podman/Docker)
python scripts/build_release.py            # -> dist/astral-atlas-<versi>-linux-<arch>.tar.gz
python scripts/build_release.py --no-build-bundle   # pakai dist/AstralAtlas yang ada

# Bundle Windows (harus dijalankan di Windows)
python scripts/build_bundle.py --windows-zip   # -> dist/astral-atlas-<versi>-windows-x86_64.zip
```

- Launcher memasang `~/.local/share/applications/astral-atlas.desktop` dan ikon
  `astral-atlas` ke `~/.local/share/icons/hicolor/`, lalu aplikasi muncul di
  menu/rofi sebagai **Astral Atlas** tanpa terminal. `--dry-run`, `--no-build`,
  `--python`, `--applications-dir`, dan `--icons-dir` tersedia.
- Bundle onedir berukuran **480 MB** (arsip `.tar.gz` ~199 MB), terdiri dari UI
  `web/dist`, model CTC 1 MB, manifest/mask chart, helper portal, helper jendela
  WebKitGTK, dan dependensi Python (OpenCV, ONNX Runtime, NumPy, websockets,
  pywebview, mss). `assets/maps`, `assets/appsample_cache/charts`, cache
  tile/kuro, dan RapidOCR tidak ikut.
- Dependensi sistem **tidak** dibungkus: `grim` (Wayland), WebKitGTK 4.1 +
  PyGObject (paket distro), dan untuk `--backend portal`: xdg-desktop-portal,
  PipeWire, GStreamer `pipewiresrc`, serta system Python dengan `dbus`/PyGObject.
  Detail build, smoke test, batasan, dan uninstall ada di `docs/SETUP.md`; untuk
  pengguna akhir ada di `docs/INSTALL.md`.
- Linux butuh WebKitGTK + PyGObject dari distro (`webkit2gtk-4.1`, `python-gobject`);
  skrip menambahkan `site-packages` sistem ke path kalau venv tidak punya `gi`.
  Di bundle, bila `gi` tidak cocok dengan Python bundle, jendela native dibuka
  lewat helper system Python; `--browser` selalu tersedia sebagai fallback.
- `--doctor` memeriksa sesi grafis, backend capture, jendela native, browser
  cadangan, dan aset, lalu mencetak hint paket sesuai distro.
- `--headless` tetap mencetak URL UI tanpa membuka jendela.
- Untuk pengembangan UI, `cd web && npm run dev` masih jalan seperti biasa
  (plugin Vite menyediakan API kontrol yang sama).

### Mode dev / browser (opsional)

```bash
cd web && npm run dev     # http://localhost:5173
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
- `--output NAMA_MONITOR` memilih monitor untuk backend `grim` (tersedia di
  `run_tracker.py`, `run_coord_tracker.py`, dan `run_desktop.py`). Di Hyprland
  tracker tetap otomatis mengikuti monitor tempat game tampil; `--output`
  menolong di compositor tanpa `hyprctl`.
- `--game-class TOKEN1,TOKEN2` (atau env `WUWA_GAME_CLASSES`) mengganti daftar
  class window game untuk visibility gate (default `steam_app_,wuthering,
  client-win64`). Flag menang atas env.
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
python scripts/update_appsample_assets.py --run                 # metadata + pipeline appsample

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
  Tracker memaksa OpenCV 1 thread dan melewati OCR saat crop HUD identik
  (frame-diff skip), jadi CPU-nya ~4 ms/frame.
- Backend capture `auto` (default) memakai backend platform: `grim` di
  Wayland, `mss` di X11/Windows, `bettercam` di Windows — grab on-demand,
  ringan. `--backend portal` (window capture) tetap jalan saat pindah
  workspace, tapi di Hyprland sesi screencast membuat compositor menyalin
  window penuh di CPU (~65% satu core di 2560×1440), jadi opt-in. Saat game
  tidak tampil di layar, tracker berhenti grab dan menahan posisi terakhir
  (`PAUSED`). Kalau window game tidak dikenali gate, tambahkan token class-nya
  lewat `--game-class` atau `WUWA_GAME_CLASSES`.
- `--debug` menampilkan teks yang terbaca. Uji offline:
  `python scripts/run_coord_tracker.py --image assets/sample_screen.png --once --no-server --debug`.
- Koordinat sub-map bisa tumpang tindih dengan overworld (mis. Lahai Roi vs
  Frostlands Surface). Tracker mengirim semua kandidat (`matches`); peta hanya
  berpindah saat kamu menekan **Follow player** / **Center me**, dan selalu
  menuju peta region pemain saat ini (tidak otomatis saat pindah region).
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
│   ├── run_desktop.py      # Jendela aplikasi native (pywebview) + server lokal
│   ├── install_launcher.py # Pasang/hapus launcher .desktop + ikon Linux
│   └── build_bundle.py     # Build + smoke test bundle onedir PyInstaller
├── packaging/              # Template .desktop, ikon Astral Atlas, spec bundle
├── tracker/                # Python tracker agent
│   ├── capture/            # Passive capture backends (grim/mss/bettercam/portal)
│   ├── cv/                 # Matcher, donut mask, stability/state machine
│   ├── control.py          # Start/stop tracker (source & frozen --run-tracker)
│   ├── paths.py            # Resolusi path source checkout vs bundle _MEIPASS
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
tidak dikirim ke tracker. Di aplikasi desktop, desktop shell menyimpan daftar
*found* secara terpusat di `~/.local/share/astral-atlas/collected.json` dan
menyiarkannya lewat SSE (`/api/events`, event `collected-changed`), jadi
jendela peta utama dan overlay mini-map selalu sinkron dan progres tetap ada
setelah aplikasi ditutup/dibuka lagi. Di browser biasa (tanpa desktop shell)
status memakai `localStorage` + event `storage`. Marker yang sudah *found*
tampil redup dengan badge centang mint di kedua peta, dan bisa di-toggle balik.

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
- Gambar peta, tile hasil generate, marker, ikon, `regions.json`, `config.json`, `web/dist`, `build/`, dan `dist/` **tidak di-commit** (lihat `.gitignore`). Pengguna menyediakan aset secara lokal.
- Tracker hanya membaca piksel layar lewat API OS; tidak membuka proses game, tidak membaca memori, dan tidak mengirim input.
- Setelah patch game: `python scripts/update_appsample_assets.py --run` lalu `cd web && npm run build`. Sumber data, langkah manual, dan lisensi lengkap ada di `docs/ASSETS.md`.
- Kode berlisensi MIT (`LICENSE`). Arsip rilis publik dibangun dari checkout bersih dengan mengambil aset runtime dari sumber publik saat build; aset game tetap milik Kuro Games dan model CTC tetap GPL-3.0. Tidak ada lisensi atas aset game yang diberikan proyek ini; lihat [`THIRD_PARTY_NOTICES.md`](THIRD_PARTY_NOTICES.md) dan [`docs/ASSETS.md`](docs/ASSETS.md) sebelum mendistribusikan ulang.
- Proyek ini tidak berafiliasi dengan Kuro Games. Semua aset game adalah hak cipta pemiliknya.
