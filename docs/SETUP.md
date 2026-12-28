# Setup, Kalibrasi & Troubleshooting

Dokumen ini menjelaskan setup Phase 1–4: foundation, capture, kalibrasi, CV engine, WebSocket bridge, dan web UI. Semua perintah dijalankan dari root project `wuwa-live-map/` kecuali yang ditandai `cd web`.

---

## 1. Instalasi

Prasyarat: **Python 3.11+** dan akses sesi grafis.

```bash
python3 -m venv .venv
source .venv/bin/activate
pip install -e ".[dev]"
```

Windows (PowerShell):

```powershell
python -m venv .venv
.venv\Scripts\Activate.ps1
pip install -e ".[dev]"
pip install bettercam
```

Jika tidak ingin memasang package editable, dependensi juga tersedia di `tracker/requirements.txt` dan script bisa dijalankan lewat `.venv/bin/python scripts/...`.

Backend capture yang didukung:

| Platform | Backend | Status |
| :--- | :--- | :--- |
| Wayland wlroots (Hyprland/Sway) | `grim` | Diuji penuh (termasuk pindah monitor) |
| Linux X11 | `mss` | Diuji live di sesi X11 (Xwayland rootful): capture + `--output <monitor>` |
| Windows 10/11 | `bettercam` → fallback `mss` | Unit test lengkap; live test ditunda (tanpa mesin Windows) |
| GNOME/KDE Wayland | `portal` | Diuji di Hyprland; compositor lain best-effort |

Cek backend yang terdeteksi:

```bash
python scripts/capture_test.py --list
```

Override manual bisa lewat env `WUWA_CAPTURE_BACKEND=grim`, flag `--backend`, atau `capture.backend` di `config.json`.

---

## 2. Setting Game

| Item | Nilai |
| :--- | :--- |
| Mode layar | Borderless Windowed |
| Resolusi referensi | 1920×1080, scale 1 |
| Minimap | Tampil, **Locked North** |
| Region uji | Satu region (mis. Jinzhou) |

Aplikasi tidak meng-hook proses game. Ia hanya mengambil piksel layar; pastikan game terlihat (bukan tertutup window lain) saat capture.

---

## 3. Kalibrasi ROI Minimap

Kalibrasi menentukan kotak minimap di layar. Hasilnya disimpan sebagai **rasio** terhadap resolusi, **plus** resolusi dan ROI piksel saat kalibrasi. Jika resolusi berubah, tracker menolak memakai kalibrasi lama (PRD FR-2a).

### Mode GUI

```bash
python scripts/calibrate_roi.py
```

Drag kotak mengelilingi minimap, lalu tekan ENTER/SPACE. Screenshot penuh diambil lewat backend aktif.

### Mode tanpa GUI

```bash
# x,y,w,h atau "x,y wxh"
python scripts/calibrate_roi.py --roi "1590,40 260x260"
```

Menyimpan screenshot untuk referensi:

```bash
python scripts/calibrate_roi.py --roi "1590,40 260x260" --screenshot assets/calibration/screen.png
```

Kalibrasi dari screenshot lama (mis. untuk eksperimen Phase 0):

```bash
python scripts/calibrate_roi.py --image shot.png --roi "1590,40 260x260"
```

Multi-monitor di Hyprland: tentukan monitor game secara eksplisit agar offset koordinat benar.

```bash
python scripts/calibrate_roi.py --output eDP-1 --roi "..."
```

### Skala (`scale_ratio`)

`scale_ratio` = **1 piksel minimap setara berapa piksel peta dunia**. Nilai ini dipakai Phase 3 untuk me-resize crop sebelum `matchTemplate`.

- Jika sudah tahu nilainya: `--scale-ratio 3.2`.
- Jika belum: gunakan fallback dua titik (bagian 4).
- Kalibrasi ulang ROI tanpa `--scale-ratio` akan **mempertahankan** skala sebelumnya, kecuali ROI berubah sehingga offset dua titik dibuang.

`config.json` yang dihasilkan terlihat seperti ini:

```json
{
  "version": 1,
  "log_level": "INFO",
  "capture": { "backend": "auto" },
  "server": { "host": "127.0.0.1", "port": 8765 },
  "calibration": {
    "screen": { "width": 1920, "height": 1080 },
    "roi_px": { "x": 1590, "y": 40, "width": 260, "height": 260 },
    "roi_ratio": {
      "x": 0.828125,
      "y": 0.037037,
      "width": 0.135417,
      "height": 0.240741
    },
    "scale_ratio": 3.2,
    "scale_source": "manual"
  }
}
```

Field `scale_offset` hanya muncul jika kalibrasi dua titik dipakai.

---

## 4. Kalibrasi Skala Dua Titik (Fallback)

Siapkan dua gambar:

1. **Crop minimap** (ukuran ROI, bisa dari screenshot kalibrasi).
2. **Peta dunia** yang akan dipakai CV.

Lalu tandai dua landmark yang sama di keduanya, dengan urutan A→B yang konsisten.

### GUI

```bash
python scripts/calibrate_scale.py \
  --minimap assets/calibration/minimap.png \
  --map assets/maps/jinzhou.png
```

Klik dua titik di minimap (A lalu B), kemudian dua titik yang sama di peta.

### CLI

```bash
python scripts/calibrate_scale.py \
  --minimap assets/calibration/minimap.png \
  --map assets/maps/jinzhou.png \
  --minimap-a 10,10 --minimap-b 110,10 \
  --map-a 200,150 --map-b 500,150
```

Hasil: `scale_ratio = 3.0`, offset `(170, 120)`, dan `scale_source = "two_point"`. Kalibrasi ROI harus sudah ada sebelum tool ini dijalankan.

---

## 5. Uji Capture

```bash
# pakai ROI dari config.json (binding dicek terhadap resolusi saat ini)
python scripts/capture_test.py --frames 10

# paksa full screen
python scripts/capture_test.py --full --frames 3

# simpan frame terakhir untuk inspeksi
python scripts/capture_test.py --frames 5 --save assets/capture/last_frame.png
```

Contoh hasil di mesin dev (Hyprland, `grim`, ROI 200×200):

```text
backend: grim | screen: 1920x1080
using calibrated ROI x=32 y=23 w=200 h=200
  frame  1/10: 200x200 in 13.8 ms
summary: avg 16.8 ms | grab-only 59.6 FPS
```

Jika muncul error `calibration was made for 2560x1440...`, jalankan ulang `calibrate_roi.py` pada resolusi sekarang.

### Window capture via portal (opsional)

Backend `grim` menangkap monitor yang sedang tampil. Kalau kamu ingin tracker
tetap membaca window game saat pindah workspace, gunakan backend `portal`
(xdg-desktop-portal + PipeWire):

```bash
python scripts/run_tracker.py --backend portal --map ~/maps/jinzhou.png
```

Saat pertama kali dijalankan, dialog share akan muncul. Pilih window
**Wuthering Waves**, centang **"Remember this choice for future shares"**, lalu
klik Share. Portal lalu mengirim `restore_token` yang disimpan di
`~/.config/wuwa-live-map/portal.json`, sehingga run berikutnya langsung memakai
window itu tanpa dialog. Kalau kotak itu tidak dicentang (atau portal tidak
mendukung token), dialog akan muncul lagi setiap run. Hapus file token untuk
memilih ulang window. Backend ini membutuhkan:

- `xdg-desktop-portal` + implementasi desktop (mis. `xdg-desktop-portal-hyprland`);
- PipeWire dan GStreamer `pipewiresrc`;
- system Python dengan `dbus` dan PyGObject/GStreamer (bukan venv proyek).

Cek prasyarat:

```bash
python3 -c "import dbus, gi; gi.require_version('Gst','1.0'); from gi.repository import Gst; print('portal ok')"
```

Catatan penting:

- ROI dan kalibrasi diartikan **relatif terhadap window game** yang ditangkap.
  Untuk fullscreen/borderless 1920×1080 hasilnya sama dengan kalibrasi layar.
- Portal memilih window lewat dialog; tidak ada pemilihan berdasarkan judul.
- Game yang kehilangan fokus bisa berhenti mengirim frame baru. Tracker akan
  mempertahankan posisi terakhir (tidak membuat pin acak).
- Di Windows, konsepnya sama tetapi backend-nya berbeda
  (`Windows.Graphics.Capture`), belum diimplementasikan di repo ini.

---

## 6. Pipeline Aset Peta

Aset **tidak** masuk repo (`assets/`, `web/public/tiles/`, dan
`web/public/markers/` di-ignore). Sediakan gambar peta sendiri.

### Update aset setelah patch game

```bash
python scripts/update_appsample_assets.py --check   # cek metadata tanpa menulis
python scripts/update_appsample_assets.py --run     # metadata + pipeline penuh
python scripts/update_appsample_assets.py --run --from-step 4  # mulai dari build web
```

`--run` menjalankan: decode marker -> unduh tile/stitch chart -> align chart ke
HUD -> `build_web_regions.py --all`. Sumber data, langkah manual (model CTC,
ikon Kuro, preview wgg), dan **tabel lisensi** ada di `docs/ASSETS.md`.

### Tile Leaflet

```bash
python scripts/generate_tiles.py ~/maps/jinzhou.png -o web/public/tiles --clean
```

Output: `{z}/{x}/{y}.png` (XYZ, baris 0 di atas), edge tile dipadding
transparan, dan `web/public/tiles/tiles.json` berisi `width`, `height`,
`max_zoom`, `bounds`, dll. Untuk katalog appsample, `build_web_regions.py`
menulis tile per chart ke `web/public/tiles/<slug>/` dalam format **WebP**
(default; `--tile-format png` bila perlu) — katalog 15 peta turun dari ~438 MB
ke ~98 MB.

UI memakai piramida dengan konvensi: **z = maxZoom adalah resolusi native**, z0 adalah seluruh peta. Karena itu `CRS.Simple` diskalakan `1 / 2^maxZoom` agar pin dan tile memakai koordinat piksel peta yang sama:

```js
const crs = L.extend({}, L.CRS.Simple, {
  transformation: new L.Transformation(1 / 2 ** maxZoom, 0, -1 / 2 ** maxZoom, 0),
});
L.tileLayer("/tiles/<slug>/{z}/{x}/{y}.webp", {
  tileSize: 256,
  minZoom: 0,
  maxZoom,
  noWrap: true,
  tms: false,
  bounds: [[-height, 0], [0, width]],
});
```

Daftar chart dan path tile-nya dibaca dari `/regions.json`. Jika tile belum
digenerate, UI menampilkan peringatan setup.

### Preprocessing untuk CV

```bash
python scripts/prepare_cv_map.py ~/maps/jinzhou.png
```

Menghasilkan di `assets/cv/`:

- `*_gray.png` — grayscale
- `*_clahe.png` — grayscale + CLAHE
- `*_edge.png` — CLAHE + Canny
- `*_gray_global.png`, `*_clahe_global.png` — downscale 0.5× (varian eksperimen)

Pipeline ini sama dengan yang dipakai matcher untuk minimap (PRD FR-3a): grayscale + CLAHE `clipLimit=2.0`, `tileGridSize=(8,8)`. Varian ORB di atas hanya untuk eksperimen; runtime **tidak** memakai ORB.

---

## 7. CV Matcher (Phase 3)

### Cara kerja

1. Crop ROI minimap, lalu grayscale + CLAHE (pipeline yang sama dengan peta).
2. Buat donut mask `inner=26`, `outer=86` untuk membuang panah karakter dan bingkai kompas.
3. Resize template dengan `scale_ratio` tetap (`1.640` pada baseline 1080p) dan resize mask dengan `INTER_NEAREST`.
4. **Global search:** peta + template diperkecil 0.5×, dicocokkan dengan `cv2.matchTemplate(..., cv2.TM_CCOEFF_NORMED, mask=...)`, lalu di-refine pada resolusi penuh di jendela kecil.
5. **Local tracking:** pencarian pada radius `local_search_radius` (default `180`) di sekitar posisi terakhir.
6. Filter stabilitas: threshold `0.53`, `lost_lock_after=3`, jump gate `400 px`, EMA `0.35`.

Parameter ada di `config.json`:

```json
"tracking": {
  "confidence_threshold": 0.53,
  "lost_lock_after": 3,
  "max_jump_px": 400.0,
  "ema_alpha": 0.35,
  "local_search_radius": 180,
  "mask_inner_radius": 26,
  "mask_outer_radius": 86
}
```

> **Kenapa 0.53?** Uji live menemukan menu **Terminal** menghasilkan false match
> `0.489` pada aset uji, sementara frame dunia nyata stabil di `0.63–0.66`.
> Threshold `0.48` membuat menu ikut ter-`LOCKED`; `0.53` menolaknya tanpa
> memotong frame transisi yang masih sekitar `0.55`.

### Probe matcher

```bash
# Baseline aset nyata (tanpa game)
python scripts/match_probe.py --scale 1.64

# Debug overlay + hasil JSON
python scripts/match_probe.py --scale 1.64 --json \
  --debug-out /tmp/opencode/match.png

# Uji local tracking di sekitar koordinat tertentu
python scripts/match_probe.py --scale 1.64 --local-from "1000,730" --radius 180
```

Output yang diharapkan pada aset Phase 0:

```text
scale       : 1.6400
center      : x=1024.00 y=750.00
confidence  : 0.6398 (global)
threshold   : 0.53
lock        : OK
timing      : map init 2.3 ms, match 31.8 ms
```

Jika confidence jauh di bawah `0.53`, periksa skala, ROI, dan apakah gambar peta yang dipakai sama dengan saat kalibrasi.

---

## 8. Live Tracking & Web UI (Phase 4)

### Jalankan tracker

```bash
# Live capture (butuh sesi grafis + kalibrasi)
python scripts/run_tracker.py --map ~/maps/jinzhou.png

# Replay screenshot (untuk mengembangkan UI tanpa game)
python scripts/run_tracker.py --source image \
  --image assets/sample_screen.png --map assets/sample_map_zoom_in.png

# Tanpa WebSocket, hanya log posisi
python scripts/run_tracker.py --map ~/maps/jinzhou.png --no-server
```

Tracker mengirim payload `{x, y, confidence, state, timestamp}` dengan target **5 Hz** ke `ws://127.0.0.1:8765`. Status yang dikirim: `LOCKED`, `SEARCHING`, `PAUSED`, `LOST_LOCK`; `DISCONNECTED` diturunkan oleh UI saat koneksi putus.

Opsi penting:

| Flag | Default | Keterangan |
| :--- | :--- | :--- |
| `--host` | `127.0.0.1` | `0.0.0.0` untuk akses LAN (opt-in) |
| `--port` | `8765` | Port WebSocket |
| `--fps` | `5` | Frekuensi update |
| `--source` | `live` | `live` atau `image` |
| `--duration` / `--loops` | tanpa batas | Berguna untuk smoke test |
| `--quiet` | mati | Hanya cetak perubahan state |

Bind LAN tidak punya autentikasi. Hanya gunakan di Wi-Fi/LAN tepercaya dan jangan port-forward ke internet.

### Jalankan UI

```bash
cd web
npm install
npm run dev        # http://localhost:5173
npm run build      # cek TypeScript + build produksi
```

Endpoint WebSocket dapat dioverride dengan query string:

```text
http://localhost:5173/?ws=ws://192.168.1.20:8765
```

### Aplikasi desktop (tanpa browser)

```bash
pip install -e ".[desktop]"
cd web && npm run build && cd ..
python scripts/run_desktop.py
```

`run_desktop.py` menyajikan `web/dist` di `127.0.0.1` (port acak) lalu membuka
jendela native lewat `pywebview`: **WebKitGTK** di Linux, **WebView2** di
Windows, **WKWebView** di macOS. Karena UI dan API kontrol berada di origin yang
sama, aplikasi tidak butuh Vite maupun browser.

| Flag | Default | Keterangan |
| :--- | :--- | :--- |
| `--port` | `17500` | Port server UI (port tetap supaya `localStorage` bertahan; otomatis pindah bila terpakai) |
| `--tracker-port` | `8765` | Port WebSocket tracker yang dipakai aplikasi |
| `--backend` | `auto` | Backend capture tracker (`auto` = default platform: grim/mss/bettercam; `portal` opt-in) |
| `--fps` | `2` | Frekuensi update tracker |
| `--output` | — | Nama monitor untuk `grim` (mis. `HDMI-A-1`); di Hyprland tetap ikut monitor game otomatis |
| `--game-class` | default | Token class window game, dipisah koma (atau env `WUWA_GAME_CLASSES`); flag menang atas env |
| `--dev URL` | — | Buka dev server yang sudah jalan, bukan `web/dist` |
| `--headless` | mati | Sajikan saja tanpa jendela, cetak URL-nya |

- Linux butuh `webkit2gtk-4.1` + `python-gobject` dari distro. Kalau venv tidak
  punya `gi`, skrip menambahkan `site-packages` sistem ke `sys.path`.
- UI membaca `/app-config.json` (disediakan server desktop) untuk tahu port
  tracker, jadi `--tracker-port` selalu dipakai meski browser punya setelan lama.
- **Data pengguna bertahan antar-launch:** jendela memakai `private_mode=False`
  dengan folder data di `~/.local/share/astral-atlas` (Linux),
  `%LOCALAPPDATA%\AstralAtlas` (Windows), atau
  `~/Library/Application Support/AstralAtlas` (macOS). Port UI yang stabil
  menjaga origin tetap sama, jadi marker *found*, peta aktif, dan offset dot
  tidak hilang saat aplikasi ditutup.
- Panel *Capture process* tetap menampilkan tombol **Start tracker** /
  **Stop tracker**; di aplikasi desktop keduanya memakai API loopback yang sama
  dengan dev server.

### Launcher menu Linux (rofi/menu aplikasi)

```bash
python scripts/install_launcher.py
```

Perintah ini:

- membangun `web/dist` lewat `npm run build` bila `web/dist/index.html` belum
  ada (butuh Node.js/npm; `--no-build` menolak build, `--no-install` melewati
  `npm install`);
- menulis `~/.local/share/applications/astral-atlas.desktop` dengan `Exec`
  absolut ke `.venv/bin/python scripts/run_desktop.py`, `Path` root repo,
  `Icon=astral-atlas`, dan `Terminal=false`;
- menyalin SVG + PNG 16–512 px ke
  `~/.local/share/icons/hicolor/.../apps/astral-atlas.*`;
- memvalidasi dengan `desktop-file-validate` bila tersedia dan me-refresh cache
  menu/ikon (`update-desktop-database`, `gtk-update-icon-cache`, best-effort).

Setelah itu cari **Astral Atlas** di rofi/menu aplikasi — tidak perlu terminal.
Hapus dengan `python scripts/install_launcher.py --uninstall`. Opsi lain:
`--dry-run` (cetak isi `.desktop` tanpa menulis launcher/ikon), `--python PATH`,
`--applications-dir DIR`, dan `--icons-dir DIR` (berguna untuk uji terisolasi).

### Bundle Linux onedir (PyInstaller)

Untuk menjalankan tanpa venv/Node di mesin target Linux. Ada dua jalur:

**1. Build portabel + arsip rilis (disarankan, dipakai untuk rilis):**

```bash
# Butuh podman atau docker; build bundle di Debian 12 (glibc 2.36, CPython 3.11)
python scripts/build_release.py
# -> dist/astral-atlas-0.8.0-linux-x86_64.tar.gz (+ .sha256), ~199 MB

# Pakai bundle lokal yang sudah ada (mis. setelah build_bundle.py)
python scripts/build_release.py --no-build-bundle
```

`scripts/build_release.py` memakai `packaging/Containerfile.bundle` untuk build
di Debian 12, lalu menyalin `AstralAtlas/`, `install.sh`,
`packaging/README-RELEASE.txt`, `packaging/icons/` (jadi pohon hicolor), dan
`VERSION` ke folder `astral-atlas-<versi>-linux-<arch>/`, memvalidasi layout
wajib, lalu membuat `.tar.gz` + `.sha256`. Opsi `--local` memakai Python host
(hanya cocok untuk host dengan glibc yang sama atau lebih lama).

**2. Build bundle lokal saja:**

```bash
pip install -e ".[dev,desktop,bundle]"
cd web && npm install && npm run build && cd ..   # segarkan UI
python scripts/build_bundle.py                    # -> dist/AstralAtlas/
./dist/AstralAtlas/AstralAtlas --doctor
```

Seluruh folder `dist/AstralAtlas/` harus dipindah/di-copy bersama (executable
`AstralAtlas` + `_internal/`); `dist/` dan `build/` git-ignored. Entry point
tunggal `packaging/astral_atlas.py` menjalankan aplikasi desktop, atau tracker
saat dipanggil dengan `--run-tracker` (dipakai `TrackerControl` di mode frozen).

**Isi dan ukuran terukur (build Debian 12, 0.8.0):**

| Bagian | Ukuran |
| :--- | :--- |
| Arsip `.tar.gz` | ~199 MB |
| Total bundle | ~480 MB (503 MB byte; `_internal` berisi ~16.000 file) |
| `_internal/web/dist` (UI, tile WebP, ikon, marker) | 88,6 MB |
| `_internal/assets` (model CTC 1,1 MB + manifes/mask chart ~124 KB) | 1,0 MB |
| OpenCV (`cv2` + `opencv_python.libs`) | 83,8 MB |
| ONNX Runtime | 34,9 MB |
| NumPy (`numpy` + `numpy.libs`) | 13,5 MB |
| Lain-lain (Python 3.11, websockets, pywebview JS, mss, helper) | sisanya |

Tidak disertakan: `assets/maps` (422 MB), `assets/appsample_cache/charts`
(256 MB), `assets/appsample_cache/tiles`, `assets/kuro_cache`, RapidOCR.
Konsekuensinya `--reader rapid` tidak tersedia di bundle; default memakai model
CTC yang dibundel.

**Installer rilis (`packaging/install.sh`):**

```bash
tar -xzf dist/astral-atlas-0.8.0-linux-x86_64.tar.gz
cd astral-atlas-0.8.0-linux-x86_64
./install.sh                 # ~/.local/opt/astral-atlas + ~/.local/bin + .desktop + ikon
./install.sh --dry-run       # rencana tanpa menulis
./install.sh --help          # semua opsi
~/.local/opt/astral-atlas/install.sh --uninstall [--purge]
```

- Tanpa root; menolak menimpa prefix asing (butuh penanda `.astral-atlas-install`).
- Upgrade = jalankan `./install.sh` dari arsip baru; data pengguna di
  `~/.local/share/astral-atlas` dipertahankan.
- Uninstall menghapus aplikasi, wrapper, `.desktop`, dan ikon; `--purge` juga
  menghapus data pengguna.
- `StartupWMClass=AstralAtlas` cocok dengan `GLib.set_prgname` di helper.

**Mode jendela & fallback (`scripts/run_desktop.py`):**

- `--doctor`: cetak laporan sesi grafis, backend capture, jendela native,
  browser cadangan, deteksi jendela/monitor (`_check_detection`: Hyprland /
  X11 / Win32 / tidak ada), dan aset; exit 1 bila ada kegagalan. Di Windows
  pemeriksaan jendela/browser memakai WebView2 + fallback `--browser`.
- `--version`: cetak versi.
- Urutan jendela native: pywebview bawaan bundle → helper WebKitGTK system
  Python (`tracker/window_helper.py`) → pesan error dengan saran `--browser`
  (plus `notify-send` bila ada).
- `--browser`: paksa UI di browser sistem (xdg-open dengan env bersih).
- `--headless`: cetak URL UI dan layani tanpa jendela.

**Isolasi `LD_LIBRARY_PATH`:** PyInstaller menambahkan `_internal` ke
`LD_LIBRARY_PATH` dan menyimpan nilai lama di `LD_LIBRARY_PATH_ORIG`. Proses
sistem yang di-spawn dari bundle (`hyprctl`, `grim`, `xdg-open`, `notify-send`,
`python3` untuk helper/portal) memakai `tracker.paths.system_env()` yang
mengembalikan path pustaka asli. Tanpa ini, `hyprctl` gagal dengan
`GLIBCXX_3.4.32 not found`, `/bin/sh` (dipakai xdg-open) gagal dengan
`undefined symbol: rl_print_keybinding`, dan helper PyGObject gagal dengan
`undefined symbol: g_pointer_bit_unlock_and_set`. Dikunci oleh
`tests/test_system_env.py` dan `tests/test_paths.py`.

**Prasyarat runtime yang tidak dibundel:**

- Wayland wlroots/Hyprland: `grim` (+ `hyprctl` untuk visibility gate/monitor) —
  backend default.
- Jendela native: WebKitGTK 4.1 + PyGObject (`gi`). Bila `gi` tidak cocok dengan
  Python 3.11 di dalam bundle (umum di distro dengan Python lain), jendela
  native dibuka lewat `tracker/window_helper.py` dengan `python3` sistem;
  `WUWA_WINDOW_PYTHON` bisa memilih interpreter lain.
- Opsional `--backend portal`: xdg-desktop-portal + implementasi compositor,
  PipeWire, GStreamer `pipewiresrc`, dan system Python dengan `dbus`/PyGObject.
- X11: `mss` sudah ikut dibundel, tetapi live capture X11 belum diuji di mesin
  asli.

**Smoke test otomatis** (`scripts/build_bundle.py`, dapat dilewati dengan
`--skip-smoke`):

1. `--help`, `--version`, `--run-tracker --help`, dan `--run-tracker --version`;
2. menyalin bundle ke `/tmp`, lalu tracker `--image sample_screen.png --once
   --no-server` dari cwd sementara -> `LOCKED region=mengzhou` tanpa membaca
   aset repo;
3. server `--headless --port acak`: `/`, `/regions.json` (15 region),
   `/markers/main.json`, tile WebP, ikon PNG, dan `/app-config.json`.

Diuji manual: jendela helper WebKitGTK dari bundle terpasang (class
`AstralAtlas`, storage di `~/.local/share/astral-atlas`), overlay helper
(`--overlay`: jendela 360×400 mini-map frameless, floating + pinned di monitor
game, click-through on), `--browser` memanggil `xdg-open`, `--doctor` lolos di
bundle Debian 12, tracker `--backend grim` berjalan dengan `hyprctl`/`grim`
dari bundle, installer default/custom/upgrade/uninstall/purge, dan
`desktop-file-validate` menerima entri launcher.

**Bundle Windows (dibangun native di Windows):**

```powershell
pip install -e ".[dev,desktop,bundle]"
pip install bettercam                     # opsional (DXGI; fallback mss tetap ada)
python scripts/build_bundle.py --windows-zip
# -> dist/AstralAtlas/AstralAtlas.exe + dist/astral-atlas-<versi>-windows-x86_64.zip (+ .sha256)
```

Spec `packaging/astral-atlas.spec` memilih backend pywebview WinForms +
EdgeChromium, `mss`, dan `bettercam` (opsional, lewat `collect_all`) di
Windows, serta menyertakan `webview/lib` (DLL WebView2) bila ada. PyInstaller
tidak di-cross-compile dari Linux: `--windows-zip` menolak host non-Windows.
`packaging/README-WINDOWS.txt` ikut masuk zip. Workflow
`.github/workflows/release-windows.yml` menjalankan build + smoke test
(`--version`, `--help`) di `windows-latest` saat tag `v*`. **Belum pernah
dijalankan/diuji di Windows nyata.**

**Batasan:**

- Bundle bersifat platform-specific (glibc/arsitektur build). Build rilis
  container memakai Debian 12 supaya jalan di glibc ≥ 2.36 (Debian 12+, Ubuntu
  22.04+, Fedora 36+); bila build jatuh ke `--host-fallback`, `MIN_GLIBC` dan
  README mencatat glibc host yang sebenarnya (bukan janji 2.36). Arsitektur
  mengikuti build (x86_64). Windows memakai zip onedir terpisah di atas
  (tidak bisa dibangun dari Linux).
- Overlay `--overlay`/tombol *Show overlay* jalan di kedua mode jendela native:
  pywebview bawaan bundle dan helper system Python (`window_helper.py`). Di mode
  helper, shell berkomunikasi lewat protokol JSON per baris di stdin/stdout
  (`HelperChannel`, prefix `@@astral@@`); helper membuat `Gtk.Window` frameless
  + keep-above, click-through memakai `Gdk.Window.set_pass_through`, dan
  `hyprctl` tetap memindahkan + mem-pin overlay ke monitor game. Overlay tidak
  tersedia di mode `--browser`.
- Tracker anak dijalankan dengan `cwd` = home, jadi `config.json` tidak dibaca
  dari repo; letakkan `~/config.json` bila membutuhkan override config.
- Uninstall bundle manual cukup hapus foldernya; instalasi lewat `install.sh`
  pakai `--uninstall`. Data `localStorage` jendela ada di
  `~/.local/share/astral-atlas` dan dapat dihapus terpisah.

### Kontrol tracker dari UI

Baik aplikasi desktop maupun dev server (`npm run dev`) membuka API kontrol
loopback (`/api/tracker/status|start|stop|picker`). Panel **Capture process** di
kiri menampilkan status tracker dan tombol **Start tracker** / **Stop tracker**,
jadi tidak perlu menghafal perintah terminal.

- Status yang terlihat: **Off**, **Starting**, **Pick window**, **On air**,
  **Stopping**, atau **Error**, plus 14 baris log terakhir.
- Dialog share screen tetap milik sistem (xdg-desktop-portal), jadi tidak bisa
  digambar di dalam halaman. Di Hyprland dialog otomatis dipindah ke workspace
  aktif setelah Start; tombol **Bring picker to this workspace** tersedia kalau
  dialog masih tidak terlihat. Pilih window **Wuthering Waves**, bukan Steam.
- Kalau portal sudah menyimpan pilihan window, Start langsung masuk **On air**
  tanpa dialog.
- API hanya menerima request dari `127.0.0.1`/`localhost` dan menolak POST dari
  origin lain.
- Di luar kedua host itu (mis. `npm run build` statis dibuka langsung) panel
  menampilkan perintah CLI manual sebagai gantinya.

### Overlay mini-map always-on-top (opsional)

Aplikasi desktop bisa membuka **mini-map** mengikuti pemain di kanan-atas
monitor game (jendela frameless 360×400), jadi tidak perlu bolak-balik ke
jendela utama:

```bash
python scripts/run_desktop.py --overlay                 # buka overlay saat start
python scripts/run_desktop.py --overlay --overlay-click-through
python scripts/run_desktop.py --overlay-monitor HDMI-A-1
```

Atau nyalakan dari panel kiri **HUD overlay** → **Show overlay** (hanya muncul
di aplikasi desktop). Isi overlay (`?overlay=1`):

- **Peta ringkas** (Leaflet, tile WebP yang sama dengan aplikasi) yang
  otomatis pindah ke chart pemilik posisi live dan selalu memusat pada pemain,
  dengan zoom yang menampilkan ±2.400 px chart di sekitar pemain.
- **Marker terdekat** (maks. 160 di dalam viewport, diprioritaskan waypoint,
  chest, boss, lalu mineral) dengan ikon appsample asli per tipe, supaya tetap
  ringan di chart 13.000+ marker.
- **Ikon mengikuti zoom**: 22 px di zoom native, ±15 px saat mengikuti pemain,
  dan 8 px saat seluruh chart terlihat, jadi pin tidak menutupi peta.
- **Navigasi**: drag di area peta = pan peta; tombol `+`/`−` untuk zoom;
  **Following** berhenti ±6 detik setelah pan/zoom manual lalu kembali
  mengikuti pemain (atau tekan **Follow** untuk langsung kembali).
- **Mark found dari mini-map**: klik ikon marker di mini-map untuk
  menandai/membatalkan *found*; statusnya sama dengan peta utama. Marker found
  digambar redup dengan badge centang mint.
- **Border pindah & resize**: strip tipis di keempat tepi mini-map adalah
  pegangan untuk memindahkan jendela; grip di sudut kanan-bawah untuk resize
  (minimum 220×160). Saat **click-through** aktif, drag di mana saja pada
  overlay memindahkan jendela.
- **Live pin** dengan warna state (`LOCKED` mint, `SEARCHING` brass, `PAUSED`
  amber, `LOST_LOCK` coral, `DISCONNECTED` slate).
- Bar atas: state tracker, nama chart aktif, status koneksi. Bar bawah:
  koordinat HUD X/Y dan persentase confidence.

Catatan:

- Di Hyprland jendela overlay otomatis di-float, di-resize ke 360×400,
  dipindah ke kanan-atas monitor game, lalu di-pin (`hl.dsp.window.float` /
  `resize` / `move` / `pin`) lewat `hyprctl`; tanpa langkah ini Hyprland
  membuka jendela baru sebagai tiling dan mengabaikan ukuran 360×400. Di X11
  dan Windows overlay diposisikan lewat `window.move` (plus keep-above) dan
  `status.placement` bernilai `"window"`. Di Wayland non-Hyprland compositor
  tidak mengizinkan klien memposisikan window sendiri: overlay memakai posisi
  default, `status.placement` bernilai `"default"`, dan panel UI menjelaskan
  hal itu apa adanya.
- Di mode helper WebKitGTK, border dan grip memulai drag move/resize native
  GTK (`begin_move_drag`/`begin_resize_drag`) sehingga ditangani compositor,
  termasuk di Wayland; resize lewat jalur API memakai dispatcher Lua Hyprland
  (`hl.dsp.window.resize` lalu `move` agar sudut kiri-atas tetap) dengan
  fallback GTK di compositor lain.
- Launcher `.desktop` membuka aplikasi utama saja; overlay tetap dinyalakan
  lewat tombol **Show overlay** atau jalankan
  `python scripts/run_desktop.py --overlay`.
- Menutup jendela utama ikut menutup overlay dan menghentikan desktop shell
  (di mode pywebview lewat event `closed` jendela utama; di helper WebKitGTK
  karena loop GTK ikut berhenti).
- **Click-through** memakai `Gdk.Window.set_pass_through` di Linux/GTK dan
  gaya jendela `WS_EX_LAYERED | WS_EX_TRANSPARENT` di Windows, sehingga klik
  dan ketikan diteruskan ke game. Matikan lagi lewat panel atau
  `POST /api/overlay/click-through {"clickThrough": false}`. Jalur Windows
  sudah ada di kode + unit test tetapi belum diuji live; lihat
  [`docs/PORTABILITY.md`](PORTABILITY.md).
- Overlay tidak pernah menyentuh jendela game; ia hanya membaca WebSocket
  tracker yang sama.
- API loopback: `GET /api/overlay/status`, `POST /api/overlay/start|stop|click-through`
  (hanya `127.0.0.1`, POST menolak origin asing).

#### Simulasi overlay tanpa game

Untuk menguji mini-map tanpa membuka game, ada simulator yang mempublikasikan
payload tracker palsu (koordinat asli dari manifest chart) lewat WebSocket dan
sekaligus menyajikan `web/dist`:

```bash
.venv/bin/python scripts/simulate_tracker.py                 # loop semua chart
.venv/bin/python scripts/simulate_tracker.py --check         # cetak resolusi saja
.venv/bin/python scripts/simulate_tracker.py --regions main,rinascita,mengzhou
```

Buka `http://127.0.0.1:17500/?overlay=1` di browser (atau `?overlay=1` di
jendela aplikasi yang memakai port WS simulator) untuk melihat mini-map
berpindah chart mengikuti pemain: Huanglong → Rinascita → Mengzhou →
Septimont → Beohr → Riccioli → Roya → Sanguis → kembali ke Huanglong, lalu
sub-world. `--dwell` mengatur lama tiap titik, `--no-loop` berhenti setelah
satu putaran, `--port`/`--ui-port` mengganti port.

Catatan resolusi: tracker memilih *overworld* lebih dulu bila koordinat HUD
berada di area yang tumpang tindih. Karena itu sub-world yang koordinatnya
beririsan dengan peta utama (mis. Tethys' Deep, Avinoleum, Dimmr, Simulacrum)
masih tampil di chart overworld-nya dan alternatifnya tersimpan di
`payload.matches`; `--frame` di tracker dipakai untuk mem-pin scene sub-map.

### Hotkey global & quick-mark

Hotkey global yang sama jalan di Windows, X11, dan Wayland
(GNOME/KDE/Sway/Hyprland) **tanpa pengguna mengedit config apa pun**. Aplikasi
memilih backend pertama yang tersedia saat start, dengan fallback berlapis:

| Platform | Urutan backend | Sifat |
| :--- | :--- | :--- |
| Linux (X11/Wayland, WM apa pun) | **evdev** pasif `/dev/input/event*` → X11 **XRecord** → **XGrabKey** → portal **GlobalShortcuts** | evdev/XRecord tidak merebut tombol dari game; XGrabKey/portal bisa memakai tombol |
| Hyprland | evdev → bind runtime **`hyprctl eval`** (non-consuming, tanpa tulis config) → portal | bind runtime dibersihkan saat keluar |
| Windows 10/11 | **Raw Input** (`RIDEV_INPUTSINK`, pasif, tanpa admin) → `RegisterHotKey` | Raw Input tidak merebut tombol dari game |

Default keybind (bisa diubah dari panel **HUD overlay**, tersimpan di
`settings.json` data aplikasi — bukan config WM/compositor):

| Hotkey | Aksi |
| :--- | :--- |
| `Alt + Q` | Quick-mark marker terdekat dari posisi live (sama dengan `Q` di dalam aplikasi) |
| `Alt + M` | Tampilkan / sembunyikan mini-map overlay |
| `Alt + C` | Nyalakan / matikan click-through overlay |

Panel **HUD overlay** menampilkan backend aktif, daftar hotkey terdaftar, dan
alasan fallback/bentrok (bind Hyprland yang sudah dipakai program lain tidak
ditimpa; `RegisterHotKey`/`XGrabKey` yang bentrok dilewati dan dilaporkan).
`--doctor` juga melaporkan backend hotkey yang akan dipakai. Kalau tidak ada
backend global yang tersedia, `Q` tetap bekerja saat jendela aplikasi fokus dan
UI menjelaskan statusnya. Matikan seluruh hotkey global dengan `--no-hotkeys`.

**Status uji:** evdev, bind runtime Hyprland, dan registrasi portal di Hyprland
sudah diuji live. X11 desktop nyata (XRecord/XGrabKey), Windows (Raw
Input/RegisterHotKey), deteksi jendela/monitor Win32/EWMH, dan dialog portal
GNOME/KDE sudah ada di kode + unit test (termasuk CI `windows-latest`), tetapi
belum diuji live. Rincian dan matriks status: [`docs/PORTABILITY.md`](PORTABILITY.md).

Di dalam jendela aplikasi, tekan **Q** (tanpa Ctrl/Alt/Meta, bukan saat mengetik
di kolom input) untuk menandai marker terdekat dari posisi live sebagai *found*,
atau membatalkannya kalau sudah ditandai. Radius pencarian mengikuti lebar chart
(`quickMarkRadius`: 60–240 px chart), marker terdekat yang dipilih, lalu muncul
toast singkat berisi nama dan jarak. Shortcut ini bekerja di panel mana pun dan
tidak mengubah peta aktif.

Cara kerja hotkey global: backend evdev/XRecord/Raw Input/portal memanggil
aksi langsung di proses shell; jalur Hyprland menjalankan `curl` (fallback
`python3`) yang POST ke `http://127.0.0.1:<port-ui>/api/hotkey/<aksi>`. Shell
meneruskannya ke UI lewat server-sent events (`/api/events`) untuk quick-mark,
atau langsung ke overlay untuk toggle. Event Source tetap tersambung walau
jendela utama tertutup game, jadi penandaan tetap terjadi saat fokus di game.
Kontrak loopback/SSE ini netral platform dan dipakai semua backend.

### Ultrawide & multi-monitor

- Layar 21:9/32:9 didukung untuk dua kemungkinan: game full-width (HUD di
  x=0) atau pillarbox 16:9/16:10/4:3 di tengah. Band HUD melebar sesuai offset
  pillarbox, dan `CtcReader` memindai offset itu saat x=0 tidak yakin. Diuji
  dengan frame sintetis 3440×1440, 5120×1440, dan 2560×1080.
- Multi-monitor di Hyprland: `game_visible()` melaporkan nama monitor yang
  menampilkan game, lalu `grim`/`mss` diarahkan ke monitor itu
  (`select_output`) dan ukuran band/OCR mengikuti resolusinya. Diuji live
  dengan output virtual kedua; uji dengan dua monitor fisik masih ditunda.

### Marker layer

Marker dibaca per chart dari `/markers/<slug>.json` (daftar chart di
`/regions.json`), semuanya di-generate oleh `scripts/build_web_regions.py`
dari cache appsample yang git-ignored:

```bash
python scripts/build_web_regions.py --all
```

```json
[
  { "id": "30:48824", "name": "Chest / Tidal Heritages", "category": "Featured",
    "group": "Featured", "type": "z7", "x": 1612.3, "y": 3945.62,
    "description": null, "icon": "icons/z7-pin.png" }
]
```

`x`/`y` memakai piksel chart asli (origin kiri-atas). Kategori menjadi chip
filter otomatis; ikon diambil dari `/icons/<nama>.png` (aset Kuro, git-ignored)
dengan fallback sprite kategori. Status "found" tidak dikirim ke tracker. Di
aplikasi desktop, desktop shell (`scripts/run_desktop.py`) menjadi sumber
kebenaran: daftar ID disimpan di `~/.local/share/astral-atlas/collected.json`
dan setiap perubahan disiarkan lewat SSE `GET /api/events` sebagai event
`collected-changed` (`{type, ids, revision, source}`). Kedua jendela WebView
(peta utama dan overlay mini-map) membaca `GET /api/collected/` saat start dan
memakai event tersebut, jadi menandai *Mark as found* di peta utama langsung
mengubah ikon di mini-map, klik marker di mini-map mengubah peta utama, dan
progres tetap tersimpan saat aplikasi ditutup/dibuka kembali. Di browser biasa
tanpa desktop shell, hook memakai `localStorage` (`wuwa.collected.v1`) + event
`storage`. Marker found tampil redup dengan badge centang mint, dan bisa
dibatalkan dengan klik lagi. Panel marker mendukung pencarian, filter kategori,
filter "Hide found", tombol "Show on map", "Mark as found", dan "Clear found
marks".

### Perilaku UI

- **Live pin** baru: bead bercahaya di tengah reticle kompas dengan pulse sonar; tetap presisi di tengah koordinat. State mengubah warna/animasi pin (`LOCKED` mint, `SEARCHING` brass, `PAUSED` amber, `LOST_LOCK` coral, `DISCONNECTED` slate).
- **Pemilih peta** di topbar berupa menu berkelompok per wilayah (Huanglong, Rinascita, Roy Icefield, Black Shores) dengan label ramah dan badge Surface/Layered. Peta terakhir diingat di `localStorage`.
- **Kontrol peta** di bawah-tengah: tombol zoom `+`/`−`, **Fit map** untuk melihat seluruh peta, dan **Center me** untuk kembali ke posisi pemain (sekaligus mengaktifkan follow).
- **Auto-follow** aktif secara default; pan manual mematikannya. Baris **Follow player** di panel Signal bisa diklik seluruhnya dan menjelaskan status kamera.
- **Laptop/desktop:** panel Signal di kiri, Wayfinder Index di kanan. **Mobile:** tab Map/Signal/Index dengan drawer.
- Jika tile belum ada, muncul peringatan berisi perintah `build_web_regions.py --all`.

---

## 8b. Live Map Koordinat (OCR)

Mode ini membaca angka `X,Y,Z` di kiri-bawah HUD dan memetakan langsung ke
chart appsample. Dot berada di posisi asli; minimap tidak dicocokkan ke peta.

### Siapkan aset (sekali)

```bash
python scripts/import_kuro_assets.py --region all --workers 12   # ikon marker
python scripts/update_appsample_assets.py --run                 # metadata + pipeline appsample
python scripts/fetch_ctc_model.py                               # model OCR
```

`import_kuro_assets.py` mengunduh ikon marker Kuro + data IMAO ke `assets/`
(git-ignored). `update_appsample_assets.py --run` menyegarkan metadata dari
sumber publik appsample lalu menjalankan `import_appsample.py` (decode marker),
`fetch_appsample_tiles.py` (unduh tile + stitch mosaic di
`assets/appsample_cache/charts/`), `align_appsample_regions.py` (affine chart ->
HUD), dan `build_web_regions.py --all` (tile WebP, marker, `regions.json`,
manifest tracker). `fetch_ctc_model.py` mengunduh model OCR 1 MB dari IMAO
(GPL-3.0) ke `assets/models/`; model **tidak** ikut di-commit. Detail sumber
dan lisensi: `docs/ASSETS.md`.

Proyeksi HUD memakai affine `hudToChart` per chart yang diturunkan dari
alignment chart appsample; kalibrasi skala in-game IMAO
(`assets/kuro_cache/scene-calibrations.json`) dilipat ke affine itu untuk chart
yang punya datanya (Tethys, Dimmr, Lahai, Vault, Simulacrum). Chart dan marker
lama dibersihkan otomatis saat `--all`; aset sumber di `assets/maps/` dan
`assets/kuro_cache/` tetap utuh untuk skrip alignment dan tes.

### Jalankan

```bash
# Window capture: tetap membaca game saat pindah workspace
python scripts/run_coord_tracker.py --fps 2

# Atau nyalakan dari panel Capture process di UI (aplikasi desktop / dev server)

# Uji offline memakai screenshot nyata (tanpa game)
python scripts/run_coord_tracker.py --image assets/sample_screen.png \
  --once --no-server --debug
```

Opsi penting:

| Flag | Default | Keterangan |
| :--- | :--- | :--- |
| `--backend` | `auto` | `auto` = default platform (`grim` Wayland, `mss` X11/Windows, `bettercam` Windows); `portal` opt-in untuk capture window lintas workspace |
| `--output` | — | Nama monitor untuk `grim` (mis. `HDMI-A-1`), berguna di compositor tanpa `hyprctl`; di Hyprland tracker tetap mengikuti monitor game |
| `--game-class` | default | Token class window game dipisah koma (default `steam_app_,wuthering,client-win64`; env `WUWA_GAME_CLASSES`) |
| `--reader` | `auto` | `auto` memakai CTC bila model ada, `rapid` memaksa RapidOCR |
| `--ctc-model` | `assets/models/...` | Path model alternatif (atau env `WUWA_CTC_MODEL`) |
| `--fps` | `2` | 1–3 cukup; OCR CTC ~4 ms/frame |
| `--frame` | otomatis | Pin scene, mis. `906` untuk Lahai (opsional; hanya relevan bila koordinat cocok ke beberapa layered map) |
| `--debug` | mati | Tampilkan teks hasil OCR |

Override class game juga bisa lewat environment tanpa mengubah flag:

```bash
WUWA_GAME_CLASSES="steam_app_,my-custom-class" python scripts/run_coord_tracker.py --fps 2
python scripts/run_coord_tracker.py --game-class "my-custom-class"      # flag menang atas env
python scripts/run_coord_tracker.py --output HDMI-A-1                 # paksa grim ke monitor ini
```

### Anggaran CPU (ramah PC lemah)

| Tahap | Biaya terukur |
| :--- | :--- |
| Startup (import + model ONNX) | ~2.5 s sekali per proses |
| OCR CTC per frame | ~4 ms CPU (1 thread OpenCV, early-exit 2 crop) |
| Frame HUD identik (diam/menu) | 0 ms — OCR dilewati (frame-diff skip) |
| `resolve_matches` per frame | <0.01 ms |
| Capture `grim` (default Wayland) | +2.5% Hyprland di 2 fps (8% → 10.5%) |
| Helper portal (window capture) | **0.2%** satu core — band HUD di-crop di GStreamer (`videocrop`), 2 fps, `max-buffers=1`; pipe ~0.2 MB/s, bukan 22 MB/s |
| Sesi portal terbuka (Hyprland) | **+53–65% CPU compositor** (2560×1440; copy `wl_shm` CPU di Hyprland, tak bisa diatur klien) |
| Animasi UI saat jendela tidak fokus | dijeda (`animation-play-state: paused`) |
| Server UI desktop idle | ~0.2 ms per 3 s |

Penghemat utama: `cv2.setNumThreads(1)` (default OpenCV mengikuti jumlah core:
161 ms → 37 ms CPU di mesin 16 core), early-exit voting CTC (20 inferensi → 2
saat bacaan jelas), dan crop band HUD di pipeline portal (`videocrop` sebelum
`videoconvert`: helper 4% → 0.2% satu core, pipe 22 MB/s → ~0.2 MB/s).

**Multi-monitor (Hyprland):** tracker menanyakan `hyprctl` monitor mana yang
menampilkan window game (cache 1 detik) lalu mengarahkan `grim` ke monitor itu,
jadi game di monitor kedua tetap terbaca walau fokus ada di monitor lain. Saat
game pindah workspace (tidak tampil di monitor mana pun) grab dilewati dan dot
ditahan di posisi terakhir.

**Kenapa portal opt-in:** begitu sesi screencast terbuka, Hyprland menyalin
window game 2560×1440×4 byte ke buffer `wl_shm` di CPU (~880 MB/s di 60 Hz,
~2 GB/s di 144 Hz) — bahkan tanpa satu pun grab dari kita. Itu yang membuat
video fullscreen stutter di mesin dengan VRAM/GPU mepet. Karena itu `auto`
memakai `grim` (grab on-demand) dan portal hanya dipilih eksplisit dengan
`--backend portal`. Saat game tidak tampil di layar, tracker berhenti grab dan
menahan posisi terakhir (`PAUSED`) — dot tidak hilang, hanya tidak update.

Catatan penting soal disk: capture berjalan lewat shared memory dan pipe
stdout, **bukan file** — tracker tidak menulis frame ke SSD (`/proc/<pid>/io`
`write_bytes` = 0 selama 15 detik uji; hanya token portal ~100 byte dan log
beberapa KB per sesi).

### Cara membaca koordinat

- HUD dibaca dari strip kiri-bawah yang diskalakan dengan
  `min(width/1600, height/900)`; tidak ada resolusi yang di-hardcode.
- Model CTC dilatih pada font HUD ini. Dua channel dicoba: luminance dan
  `min(R,G,B)` (latar hangat/terang tidak menenggelamkan teks abu-abu).
- Proyeksi memakai affine `hud_to_chart` per peta (diturunkan dari chart
  appsample). Untuk scene yang punya data kalibrasi IMAO
  (`scene-calibrations.json`), skala in-game hasil kalibrasi dipakai
  menggantikan konstanta grid lama `1024/850`; sisanya tetap memakai grid tile
  Kuro (`px = (x/850 + 1 - min_tile_x) * 1024`, `py = (max_tile_y + y/850) * 1024`).
- Panel Signal menampilkan **East/South dari HUD** (angka yang sama dengan
  in-game), bukan piksel peta. Payload WebSocket menyimpan keduanya: `world`
  berisi bacaan HUD, sedangkan `x`/`y` adalah piksel untuk menempatkan dot.
- Payload WebSocket menyertakan `matches` (semua peta yang memuat koordinat).
  Koordinat layered map seperti Lahai Roi (frame 906) tumpang tindih dengan
  Frostlands Surface (frame 8), jadi angka HUD saja tidak cukup untuk memilih
  layer: UI tidak berpindah peta otomatis; peta pindah saat user menekan
  **Follow player** / **Center me** ke peta region pemain saat ini.
- Gate meminta dua frame yang sama sebelum lock pertama, lalu menahan posisi
  terakhir selama 6 detik bila pembacaan gagal (menu, flash, transisi).

### Troubleshooting

| Gejala | Solusi |
| :--- | :--- |
| `CTC model not found` | Jalankan `python scripts/fetch_ctc_model.py` |
| `onnxruntime is required` | `pip install onnxruntime` lalu ulangi |
| Teks terbaca tapi region `None` | Pastikan aset region lengkap; `--debug` untuk melihat angka |
| Dot tidak muncul / peta salah saat di Lahai atau sub-map lain | Peta layered yang berbagi koordinat dengan overworld tidak ditebak otomatis; pilih peta yang benar di pemilih peta (pilihanmu diingat). Untuk memaksa satu frame lewat CLI, pakai `--frame 906`. |
| OCR sering gagal | Pastikan UI koordinat aktif di pengaturan game; coba `--reader rapid` |
| Frame rate berat di PC lemah | Turunkan `--fps 1` dan tutup UI berat; model CTC tetap ringan |
| `pywebview belum terpasang` saat menjalankan app | `pip install -e ".[desktop]"` (atau `pip install pywebview`) |
| `WebKitGTK/PyGObject tidak ditemukan` | Linux: `sudo pacman -S webkit2gtk-4.1 python-gobject` (Debian/Ubuntu: `gir1.2-webkit2-4.1 python3-gi`) |
| UI belum dibangun | `cd web && npm install && npm run build`, lalu ulangi `python scripts/run_desktop.py` |
| Ingin pakai browser saja | `python scripts/run_desktop.py --headless` lalu buka URL yang dicetak |
| Menu/rofi tidak menemukan Astral Atlas | Jalankan `python scripts/install_launcher.py`, pastikan `~/.local/share/applications/astral-atlas.desktop` lolos `desktop-file-validate`, lalu refresh menu desktop |
| Bundle gagal membuka jendela (`WebKitGTK/PyGObject tidak ditemukan`) | Jalankan `AstralAtlas --doctor` untuk hint paket distro; pasang WebKitGTK 4.1 + PyGObject, atau pakai `AstralAtlas --browser` / `--headless` |
| `hyprctl`/`grim`/`xdg-open` gagal dari bundle (`GLIBCXX_3.4.32 not found`, `rl_print_keybinding`, `g_pointer_bit_unlock_and_set`) | Bug `LD_LIBRARY_PATH` bundle; perbaiki lewat `tracker.paths.system_env()` di semua spawn proses sistem (sudah diperbaiki 0.7.0, lihat `tests/test_system_env.py`) |
| `astral-atlas` tidak ditemukan setelah install | Tambahkan `~/.local/bin` ke `PATH`, atau jalankan `~/.local/opt/astral-atlas/AstralAtlas` langsung |
| `--reader rapid` gagal di bundle | RapidOCR sengaja tidak dibundel; gunakan default CTC (model sudah ada di `_internal/assets/models/`) |
| Overlay muncul di tengah layar (bukan kanan-atas) | Wayland tidak mengizinkan klien memposisikan window sendiri; di Hyprland overlay dipindah otomatis lewat `hyprctl`. Di compositor lain, geser lewat border mini-map |
| Overlay menutupi klik ke game | Nyalakan **Click-through** di panel HUD overlay atau jalankan dengan `--overlay-click-through` |
| Drag border tidak memindahkan overlay di Wayland | Pakai jendela native (helper WebKitGTK/pywebview), bukan `--browser`. Di helper, border/grip memakai drag native GTK; di Hyprland pindah/resize lewat API juga memakai `hyprctl` |
| Map mini tidak bisa di-pan | Pastikan klik di area peta (bukan strip border 7 px); saat **Click-through** aktif input memang diteruskan ke game |
| `Q` tidak menandai apa pun | Butuh posisi live (state `LOCKED`/`PAUSED`) dan marker dalam radius; cek toast yang muncul. Tidak aktif saat fokus di kolom input |
| Hotkey global (`Alt + Q` dll.) tidak jalan | Panel **HUD overlay** (dan `--doctor`) menampilkan backend aktif, hotkey terdaftar, dan alasan fallback/bentrok. Di Linux cek apakah user bisa membaca `/dev/input/event*` (grup `input`/ACL udev); di Hyprland cek `hyprctl binds -j` untuk deskripsi "Astral Atlas" |
| `update_appsample_assets.py` gagal parse | Situs appsample berubah struktur bundle JS; lihat pesan error dan perbarui parser di `scripts/update_appsample_assets.py` (tes: `tests/test_update_assets.py`) |
| HUD ultrawide tidak terbaca (pillarbox) | Pastikan game berjalan borderless 16:9/16:10/4:3 di tengah; tracker memindai offset pillarbox otomatis |
| Dot berhenti update saat pindah workspace | Normal untuk `grim`/`mss`: capture hanya melihat layar yang tampil. Dot menahan posisi terakhir (`PAUSED`) dan lanjut saat kembali ke game. Mau tetap update lintas workspace? `--backend portal` (beban compositor naik, lihat tabel anggaran CPU). |
| Game di monitor kedua, tracker `SEARCHING` | Sudah ditangani: visibility gate membaca monitor tempat game tampil dan `grim` diarahkan ke sana, termasuk saat resolusinya beda (box OCR ikut disesuaikan). Di compositor tanpa `hyprctl`, berikan `--output NAMA_MONITOR`. |
| Tracker selalu `PAUSED` padahal game tampil | Class window game tidak cocok dengan daftar default. Cek `hyprctl clients -j` lalu jalankan dengan `--game-class TOKEN` (atau env `WUWA_GAME_CLASSES`). |
| Video fullscreen stutter saat tracker jalan | Kamu memakai `--backend portal` di Hyprland: sesi screencast menyalin window di CPU. Pakai default (`grim`) atau taruh game di monitor lain. |
| `portal did not respond` / DBus NoReply | Portal Hyprland macet; `systemctl --user restart xdg-desktop-portal-hyprland` lalu ulangi. |

---

## 9. Test & Quality

```bash
.venv/bin/python -m pytest     # unit + synthetic + real-data regression
.venv/bin/ruff check .
cd web && npm run build
```

Test CV mencakup:

- sintetis: template berskala, mask donut, global/local search;
- state machine: pause, lost lock, re-lock, jump gate, EMA;
- regresi aset nyata: `tests/test_cv_real.py` otomatis **skip** bila `assets/` tidak ada, dan menegaskan center `(1024,750) ± 3`, skor `>= 0.60`;
- WebSocket: publish, replay payload terakhir ke client baru, multi-client, port conflict.

Test tidak membutuhkan sesi grafis.

---

## 10. Troubleshooting

| Gejala | Penyebab / solusi |
| :--- | :--- |
| `grim failed: -o and -g are mutually exclusive` | Sudah ditangani: region memakai `-g`, full screen memakai `-o`. |
| `mss` menghasilkan layar hitam | Sesi Wayland. Gunakan `grim` (wlroots) atau backend `portal`. |
| `OpenCV GUI is unavailable` | Tidak ada `DISPLAY`/`WAYLAND_DISPLAY`, atau OpenCV tanpa GUI. Pakai `--roi`, `--image`, atau argumen titik CLI. |
| `calibration was made for ...` | Resolusi layar berubah. Jalankan ulang kalibrasi. |
| `scale_ratio is not set` | Jalankan `calibrate_scale.py`, `calibrate_roi.py --scale-ratio`, atau isi manual di `config.json`. |
| `backend 'portal' is not available` | Pastikan xdg-desktop-portal + PipeWire + GStreamer `pipewiresrc` terpasang, dan system Python bisa `import dbus, gi`. Lihat bagian 5. |
| Dialog portal tidak muncul / window game tidak ada | Klik **Bring picker to this workspace** di panel Capture process (Hyprland), atau pindah ke workspace dialog saat memilih. Portal memilih window aktif melalui dialog. |
| Pin diam saat game di workspace lain | Game berhenti merender saat tidak fokus. Kembali ke window game; tracker akan resume dari frame baru. |
| Capture monitor salah di multi-monitor | Berikan `--output NAMA_MONITOR` saat kalibrasi/capture (Hyprland). |
| `config file is not valid JSON` | Perbaiki/hapus `config.json`, lalu kalibrasi ulang. |
| UI menampilkan "Chart tiles missing" | Jalankan `python scripts/build_web_regions.py --all`, lalu reload. |
| Pin tidak muncul, telemetry `DISCONNECTED` | Tracker belum jalan atau port beda. Cek `ws://127.0.0.1:8765`; override dengan `?ws=...`. |
| UI dari HP tidak connect | Jalankan tracker dengan `--host 0.0.0.0` dan buka `?ws=ws://IP-PC:8765`. Pastikan firewall mengizinkan port. |
| Confidence sering `PAUSED` | Skala/ROI salah, peta beda region, atau area gua/domain tanpa referensi. Cek `match_probe.py`. |
| Posisi meloncat lalu `LOST_LOCK` | Jump gate bekerja. Jika sering terjadi, periksa tekstur peta dan threshold; global search akan melakukan re-lock. |

Catatan multi-monitor: kalibrasi menganggap ROI relatif terhadap monitor yang dipilih. Backend `grim` menambahkan offset monitor ke koordinat `-g`; backend portal memakai window game yang dipilih, bukan monitor.

---

## 11. Langkah Berikutnya

- **Uji live Windows:** jalankan `run_desktop.py` di Windows (WebView2 + `bettercam`/`mss`) di mesin asli; unit test backend sudah ada, live test belum. Uji live multi-monitor dengan dua monitor fisik juga masih ditunda.
- **Bundle Windows:** siapkan build PyInstaller/WebView2 untuk Windows bila ada mesin uji; bundle Linux onedir dan arsip rilis (`scripts/build_release.py`) sudah tersedia.
- **Overlay:** uji click-through di compositor selain Hyprland; saat ini penempatan otomatis dan pin hanya di Hyprland (di tempat lain overlay floating biasa).
- **Alur update aset:** `scripts/update_appsample_assets.py` sudah tersedia; tambahkan adapter data marker komunitas baru bila perlu dan catat lisensinya di `docs/ASSETS.md`.
- **Rotasi minimap (non-Locked North):** belum didukung (di luar MVP).
- Profil CPU/RAM di 1080p dan 1440p saat bermain aktif; tuning `--fps` per kelas perangkat.
