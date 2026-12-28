# Product Requirements Document (PRD): WuWa Live Interactive Map

> **Versi:** 0.5 (mode OCR koordinat + aplikasi desktop + portabilitas lintas platform)
> **Status:** Mode utama (OCR koordinat HUD → chart appsample) berjalan di mesin dev (Hyprland, 1920×1080). Aplikasi desktop (pywebview) sudah jalan. Hotkey global, penempatan/pin + click-through overlay, deteksi jendela/monitor, bundle Windows, dan CI Windows sudah ada di kode + unit test; **yang belum diuji live** adalah Windows, X11 desktop nyata, GNOME/KDE Wayland, multi-monitor fisik, dan DPI scaling. Target produk: **fitur yang sama di distro Linux apa pun, WM/compositor apa pun, X11/Wayland, dan Windows, tanpa edit config pengguna** — rincian backend dan celahnya ada di [`docs/PORTABILITY.md`](PORTABILITY.md).
> Poin bertanda **[ASUMSI]** masih perlu divalidasi pada dataset, resolusi, dan platform lain.
>
> **Fase lama (CV minimap):** masked `TM_CCOEFF_NORMED` (skala 1.640) menemukan karakter di `(1024, 750)` dengan skor `0.640`. Jalur ini digantikan OCR koordinat HUD karena lebih akurat dan bebas kalibrasi layar; kodenya masih ada sebagai arsip.

---

## 1. Ringkasan Produk
**WuWa Live Interactive Map** adalah **aplikasi desktop** peta interaktif untuk *Wuthering Waves* yang menampilkan **posisi karakter secara real-time** dari pembacaan koordinat `X,Y,Z` di HUD (passive screen capture + OCR).

Aplikasi ini dirancang **aman dari banned** (tidak membaca memori, tidak menyuntikkan DLL, dan tidak mengotomatisasi input), **ringan di CPU/RAM**, serta dapat berjalan native di **Linux (X11 & Wayland)** dan **Windows**.

---

## 2. Tujuan & Prinsip Utama
1. **Safety First (Zero Anti-Cheat Footprint):**
   - 100% pasif: hanya membaca piksel layar melalui API resmi OS (`X11` / `Wayland` / `DXGI`).
   - Tidak ada interaksi dengan proses game, RAM, file game, maupun traffic jaringan game.
   - Tidak ada fitur otomasi input (macro/bot).
2. **Core Reliability Over Bloat:**
   - Fokus MVP adalah **akurasi tracking, stabilitas (tidak loncat-loncat), dan efisiensi resource** (`< 5%` CPU saat aktif).
3. **Cross-Platform (Linux & Windows):**
   - Tracker Agent berjalan native di Linux dan Windows.
   - **Aplikasi desktop** (jendela native lewat pywebview: WebKitGTK / WebView2 /
     WKWebView) — pengguna tidak perlu membuka browser. UI web yang sama tetap
     bisa dibuka di browser/monitor kedua/perangkat LAN bila diinginkan.
   - **Ramah PC kelas menengah-bawah:** siapa pun yang bisa menjalankan WuWa
     harus bisa memakai tool ini. Anggaran: OCR ~4 ms/frame, 1 thread, tanpa
     thread pool OpenCV, dan OCR dilewati saat HUD tidak berubah.
4. **Evidence-Driven:**
   - Keputusan (preprocessing, threshold, skala) ditentukan dari data nyata, bukan tebakan.
5. **Legal-Clean Repo:**
   - Repo tidak berisi aset hak cipta Kuro Games (lihat bagian 8).
6. **Platform-Agnostic (bukan tool khusus mesin dev):**
   - Mesin dev (CachyOS + Hyprland, 1920×1080) hanya referensi pengujian, bukan
     batasan produk. Pengguna Fedora, Arch, Debian, openSUSE, GNOME, KDE, Sway,
     Hyprland, X11, atau Windows 10/11 harus menikmati **fitur yang sama**
     (hotkey global, overlay mini-map + click-through, capture, OCR, launcher).
   - Backend khusus platform dibungkus antarmuka yang sama dan dipilih otomatis
     dengan fallback berlapis; backend khusus compositor hanya fast-path
     opsional. Tidak ada path, monitor, atau kelas jendela yang di-hardcode.
   - **Zero-config:** pengguna tidak wajib mengedit config WM/compositor/OS
     untuk fitur apa pun, termasuk keybind. Keybind default harus jalan
     langsung dan bisa diubah dari UI aplikasi.
   - Backend yang aktif, hotkey terdaftar, dan alasan fallback/bentrok wajib
     terlihat di UI atau `--doctor` (tidak boleh gagal diam-diam). Rincian
     desain dan status per platform: [`docs/PORTABILITY.md`](PORTABILITY.md).

---

## 3. Non-Goals (Di luar Cakupan MVP)
- **Tidak** membaca koordinat `Z` (ketinggian) dari memori game.
- **Tidak** menggunakan DirectX/Vulkan overlay hook ke dalam proses game.
- **Tidak** menyertakan fitur *auto-route*, *auto-walk*, *auto-collect*, atau *macro*.
- **Tidak** mem-build fitur tambahan sebelum core tracking stabil (misal: *custom route sharing*, *cloud sync*, *hotkey overlay*).
- **Tidak** mendistribusikan gambar peta, ikon, atau dataset marker di dalam repo.
- **Tidak** mendukung minimap mode rotasi (non-Locked North) di MVP.
- **Tidak** mendukung adaptasi resolusi sepenuhnya otomatis di MVP. Mode OCR koordinat
  membaca strip HUD yang diskalakan dengan `min(width/1600, height/900)`, jadi
  sebagian besar resolusi jalan tanpa kalibrasi; kalibrasi hanya relevan untuk
  jalur CV minimap lama.

---

## 4. Target Pengguna & Lingkungan

| Komponen | Spesifikasi Target |
| :--- | :--- |
| **OS (referensi dev)** | Linux, sesi **Hyprland (Wayland, wlroots)** |
| **OS (didukung)** | Linux (X11 & Wayland) dan Windows 10/11 |
| **Perangkat** | PC/laptop yang sanggup menjalankan WuWa; kelas menengah-bawah jadi target utama |
| **Resolusi referensi** | **1920×1080, scale 1**; 1440p, 16:10, dan 720p diskalakan otomatis |
| **Mode Game** | Borderless Windowed |
| **Tampilan Map** | Aplikasi desktop (jendela native); opsional browser/HP via LAN |
| **Cakupan peta** | 15 chart appsample (Huanglong … Simulacrum Nexus), 15.547 marker |

**Prinsip: mesin dev hanya referensi pengujian, bukan batasan produk.** Aplikasi ditujukan untuk pengguna umum di Windows dan Linux. Konsekuensinya:
- Tidak ada path, compositor, atau resolusi yang di-hardcode. Semua bergantung pada config dan kalibrasi.
- Setiap backend capture berada di balik antarmuka yang sama, dan dipilih otomatis (dengan opsi override) berdasarkan OS/session.
- Mode OCR koordinat memakai registry capture yang sama: `auto` memilih default
  platform (`grim`, `mss`, `bettercam`). `portal` (window capture) tetap
  tersedia sebagai opt-in untuk tracking lintas workspace, dengan catatan di
  Hyprland sesi screencast membuat compositor menyalin window penuh di CPU.
  Menambah dukungan OS baru = menambah backend, bukan mengubah tracker.

**Matriks dukungan (target rilis):**

| Platform | Backend capture | Hotkey global | Overlay (posisi/pin + click-through) | Status uji |
| :--- | :--- | :--- | :--- | :--- |
| Linux Wayland (wlroots: Hyprland, Sway) | `portal`, `grim` | evdev (live) / portal; fast-path `hyprctl` (Hyprland, live) | Hyprland: `hyprctl` (live); lainnya posisi default jujur | Diuji penuh hanya Hyprland |
| Linux X11 (distro/WM apa pun) | `mss` | XRecord, fallback `XGrabKey` (**ada**, unit test) | `window.move` + GTK keep-above + GTK click-through (**ada**, unit test) | Query EWMH/XRandR diuji di Xwayland rootful; X11 nyata perlu penguji |
| Linux GNOME/KDE Wayland | `portal` | evdev pasif → portal `GlobalShortcuts` (**ada**, sebagian diuji live) | posisi default jujur (`placement: "default"`), GTK click-through; posisi/pin belum ada | Backend capture siap; perlu penguji |
| Windows 10/11 | `bettercam` (DXGI), fallback `mss` | Raw Input, fallback `RegisterHotKey` (**ada**, unit test) | Win32 `window.move`/keep-above + click-through layered + DPI Per-Monitor-V2 (**ada**, unit test) | Deteksi `EnumWindows`/`EnumDisplayMonitors` + bundle `.exe` ada di kode; perlu mesin/penguji Windows |

Hotkey global tidak boleh bergantung pada satu compositor: Hyprland runtime
bind hanya fast-path opsional. Detail backend, kriteria selesai, dan celah
yang diketahui ada di [`docs/PORTABILITY.md`](PORTABILITY.md).

**Resolusi:** strip HUD diskalakan dari `min(width/1600, height/900)` sehingga
1080p, 1440p, 16:10, dan 720p tidak butuh kalibrasi. Akurasi divalidasi di
1920×1080; resolusi lain diuji bertahap.

---

## 5. Kebutuhan Fungsional (MVP)

### 5.1. Passive Screen Capture & Kalibrasi (`tracker/capture/`)
- **FR-1:** Mengambil gambar area ROI minimap secara pasif di:
  - Linux X11 (`mss` / `fastgrab`)
  - Linux Wayland wlroots (`grim` pipe memori); opsi **window capture** via PipeWire / `xdg-desktop-portal` (Hyprland sudah diuji)
  - Windows (`bettercam` DXGI dengan fallback `mss`; window capture WGC direncanakan)
- **FR-2:** Tool kalibrasi satu kali (`calibrate_roi.py`) untuk menentukan posisi dan ukuran minimap. Hasil disimpan sebagai rasio relatif terhadap resolusi layar.
- **FR-2a (Binding kalibrasi):** Hasil kalibrasi (ROI, `scale_ratio`) disimpan **bersama resolusi layar dan ukuran ROI saat kalibrasi**. Jika resolusi atau ukuran ROI berubah saat runtime, tracker menolak jalan dan meminta kalibrasi ulang (tidak diam-diam memakai skala yang salah).

### 5.2. Computer Vision Position Engine (`tracker/cv/`)
- **FR-3 (UI Masking):** Mengabaikan bagian tengah minimap (ikon panah karakter) dan bingkai luar kompas agar pencocokan fokus pada kontur terrain/jalan.
- **FR-3a (Preprocessing Seragam):** Minimap dan peta dunia melewati pipeline preprocessing yang **identik** (grayscale, CLAHE, dan/atau edge/gradient). Kombinasi final dipilih berdasarkan hasil eksperimen Phase 0. Alasan: gaya visual minimap game berbeda dari artwork peta dunia, dan ini risiko utama akurasi.
- **FR-4 (Frame-Diff Skip):** Melewati pemrosesan CV jika piksel minimap tidak berubah signifikan (karakter diam atau di menu). **Status:** belum diimplementasikan; kandidat optimasi Phase 5.
- **FR-5 (Two-Stage Matching):**
  - *Global Search* saat awal / setelah *lost lock* / *teleport*: **coarse-to-fine masked template matching** (peta downscale 0.5× lalu refine full-resolution di jendela kecil). ORB sudah diuji pada aset nyata dan menghasilkan estimasi yang salah, sehingga tidak dipakai.
  - *Local Tracking* (`cv2.matchTemplate` pada radius terbatas di sekitar posisi terakhir) saat berjalan normal.
  - Mask donut `26..86` px mengecualikan panah karakter dan bingkai kompas; mask di-resize bersama template memakai `INTER_NEAREST`.
- **FR-5a (Hybrid Scale Calibration):**
  - `scale_ratio` (1 px minimap = X px peta dunia) ditentukan **sekali**: manual, fallback dua titik, atau sweep offline terhadap data nyata. Nilai baseline tervalidasi: `1.640`.
  - Disimpan di `config.json` dengan opsi **override manual**.
  - Saat runtime, minimap di-resize dengan `scale_ratio` tetap sebelum `matchTemplate` (tanpa multi-scale per frame). ORB tidak dipakai untuk estimasi skala.
- **FR-5b (Fallback Kalibrasi 2 Titik):** Jika deteksi skala otomatis gagal, tool kalibrasi menyediakan mode manual: pengguna menandai dua landmark yang sama di minimap dan di peta, lalu tool menghitung `scale_ratio` dan offset.
- **FR-6 (Stability Filters):**
  - Menahan posisi terakhir dengan status `PAUSED` / `LOST_LOCK` jika *confidence* di bawah ambang batas (menu, domain, cutscene).
  - *Distance Gating* untuk menolak lompatan koordinat yang tidak masuk akal dalam 1 frame.
  - *EMA Smoothing* agar pergerakan pin halus.
- **FR-6a (Area Non-Standar):** Saat pemain di gua, interior, atau area multi-layer yang tidak ada di peta referensi, confidence rendah akan memicu `PAUSED`/`LOST_LOCK` dengan pin tertahan di posisi terakhir yang valid. MVP **tidak** mencoba melacak di area ini.

### 5.3. Local WebSocket Bridge (`tracker/server.py`)
- **FR-7:** Mengirim payload `{ x, y, confidence, state, timestamp }` pada target ~5 Hz melalui WebSocket lokal (`ws://localhost:8765`).
- **FR-8:** Mendukung opsi bind `0.0.0.0` agar frontend bisa diakses dari perangkat lain di Wi-Fi yang sama (*Peer Link*). Default tetap `localhost`; bind LAN harus opt-in secara eksplisit.

### 5.4. Interactive Map Web UI (`web/`)
- **FR-9:** Merender *custom map tiles* menggunakan **Leaflet (`L.CRS.Simple`)**.
- **FR-10:** Menampilkan pin posisi karakter live dengan interpolasi halus dan indikator status (`LOCKED`, `SEARCHING`, `PAUSED`, `LOST_LOCK`, `DISCONNECTED`).
- **FR-11:** Toggle **Auto-Follow** agar kamera peta mengikuti karakter.
- **FR-12:** Layer marker dasar (Teleport/Beacon, Chest, Casket, dll.) dengan filter kategori dan status "Collected". Di aplikasi desktop status disimpan terpusat oleh desktop shell (`collected.json` + SSE) agar peta utama dan overlay mini-map sinkron; di browser biasa memakai `localStorage`.

### 5.4a. Mode Koordinat HUD (mode utama)
- **FR-16:** Membaca `X,Y,Z` dari strip kiri-bawah HUD dengan model CTC 1 MB
  (fallback RapidOCR), lalu memetakannya ke chart appsample lewat affine
  `hudToChart` per chart. Tidak butuh kalibrasi ROI minimap.
- **FR-17:** Katalog 15 chart appsample (Huanglong … Simulacrum Nexus) dengan
  marker dan ikon appsample; tile disimpan sebagai WebP.
- **FR-18:** Koordinat yang cocok ke beberapa layered map dipublikasikan semua
  di `matches`; UI tidak berpindah peta otomatis. Peta berpindah saat pengguna
  menekan **Follow player** / **Center me**, menuju peta region pemain saat
  ini.
- **FR-19 (Hemat daya):** OpenCV dipaksa 1 thread; OCR dilewati saat crop HUD
  identik (frame-diff skip); voting OCR berhenti setelah dua crop sepakat.

### 5.4b. Aplikasi Desktop (`scripts/run_desktop.py`)
- **FR-20:** Jendela native (pywebview: WebKitGTK / WebView2 / WKWebView) yang
  menyajikan `web/dist` dari server `127.0.0.1` — tanpa browser dan tanpa Vite.
- **FR-21:** API kontrol loopback (`/api/tracker/status|start|stop`) di origin
  yang sama dengan UI, plus `/app-config.json` berisi port tracker; hanya
  menerima request dari `127.0.0.1` dan menolak POST dari origin asing.
- **FR-22:** Tracker berjalan sebagai proses anak yang bisa di-start/stop dari
  panel *Capture process*; keluar aplikasi menghentikan prosesnya.
- **FR-22a:** Override aman untuk lingkungan berbeda: `--game-class` / env
  `WUWA_GAME_CLASSES` mengganti token class window game untuk visibility gate,
  dan `--output` memilih monitor `grim` bila `hyprctl` tidak tersedia.
- **FR-23:** Launcher Linux: `scripts/install_launcher.py` memasang
  `~/.local/share/applications/astral-atlas.desktop` (Exec absolut ke venv +
  `run_desktop.py`, `Terminal=false`) dan ikon Astral Atlas (SVG + PNG
  16–512 px) ke hicolor, membangun `web/dist` bila belum ada, memvalidasi
  dengan `desktop-file-validate`, dan menyediakan `--uninstall`.
- **FR-24:** Bundle Linux onedir (PyInstaller) lewat `scripts/build_bundle.py`:
  executable tunggal dengan dispatch `--run-tracker`, menyertakan `web/dist`,
  model CTC, manifes/mask chart, helper portal, dan helper jendela WebKitGTK;
  mengecualikan `assets/maps`, cache chart/tile, dan RapidOCR; resolusi path
  source vs `_MEIPASS` terpusat di `tracker/paths.py`; smoke test dari `/tmp`
  (CLI `--help`/`--version`, OCR offline, server headless). Dependensi sistem
  (grim, WebKitGTK/PyGObject, portal/PipeWire/GStreamer) didokumentasikan dan
  tidak dibundel.
- **FR-25:** Overlay mini-map always-on-top opsional (`--overlay`,
  `--overlay-monitor`, `--overlay-click-through`, API `/api/overlay/*`): jendela
  frameless 360×400 berisi peta ringkas Leaflet yang mengikuti pemain (chart
  pindah otomatis ke pemilik posisi live, kamera berpusat pada pemain, zoom
  ±2.400 px chart), marker terdekat (maks. 160 sesuai viewport), live pin
  berwarna state, serta bar state/chart/koneksi dan koordinat X/Y +
  confidence. Overlay bisa di-drag, di-resize dari sudut, di-pan/zoom, dan
  punya tombol Follow. Di Hyprland otomatis di-float/resize/dipindah ke
  kanan-atas monitor game dan di-pin; click-through meneruskan input ke game.
  Tidak pernah menyentuh jendela game. Tersedia di kedua mode jendela native
  (pywebview dan helper WebKitGTK system Python lewat protokol stdin/stdout);
  tidak tersedia di mode `--browser`. Perilaku lintas platform (X11/Windows,
  posisi default jujur di Wayland non-Hyprland, multi-monitor/DPI) mengikuti
  FR-32; `status.placement` melaporkan `hyprland` / `window` / `default`.
- **FR-26:** Dukungan ultrawide/pillarbox: `pillarbox_offsets` menghitung posisi
  HUD untuk 16:9/16:10/4:3 di tengah layar 21:9/32:9; band HUD tracker/portal
  melebar dan `CtcReader` memindai offset horizontal saat x=0 tidak yakin.
- **FR-27:** Hotkey quick-mark `Q`: menandai/membatalkan marker terdekat dari
  posisi live (radius mengikuti lebar chart) dengan toast singkat; diabaikan
  saat mengetik di input. Global hotkey (quick-mark, toggle overlay, toggle
  click-through) memakai backend lintas platform FR-31 dan bisa diubah dari UI.
- **FR-28:** Alur update aset: `scripts/update_appsample_assets.py` mengunduh
  metadata appsample dari sumber publik (marker bundle + mirror, markerNames,
  bundle JS situs untuk config peta, nama region, kategori marker) dan bisa
  menjalankan seluruh pipeline; tabel lisensi di `docs/ASSETS.md`.
- **FR-29:** Distribusi Linux mandiri: `scripts/build_release.py` membangun
  bundle portabel di Debian 12 (glibc 2.36, CPython 3.11) lewat
  `packaging/Containerfile.bundle` (Podman/Docker), lalu mengemas
  `astral-atlas-<versi>-linux-<arch>.tar.gz` + `.sha256` berisi `AstralAtlas/`,
  `install.sh`, ikon hicolor, README, `VERSION`, dan `MIN_GLIBC` (glibc
  terbesar yang benar-benar direferensikan ELF bundle; README memakai
  deskripsi build nyata dari `_internal/build-info.json`, termasuk saat
  `--host-fallback`). `packaging/install.sh`
  memasang tanpa root ke `~/.local/opt/astral-atlas`, wrapper
  `~/.local/bin/astral-atlas`, `.desktop` (`StartupWMClass=AstralAtlas`), dan
  ikon; mendukung `--prefix/--bin-dir/--applications-dir/--icons-dir`,
  `--dry-run`, `--no-desktop`, `--no-bin`, `--uninstall`, dan `--purge`;
  menolak menimpa prefix asing dan mempertahankan data pengguna di
  `~/.local/share/astral-atlas` saat upgrade/uninstall.
- **FR-30:** Diagnosa & fallback jendela: `--doctor` (`tracker/doctor.py`)
  melaporkan sesi grafis, backend capture, jendela native (pywebview atau helper
  WebKitGTK system Python), browser cadangan, dan aset, dengan hint paket per
  distro (Arch/Debian/Fedora/openSUSE); `--browser` membuka UI di browser sistem
  (xdg-open dengan env bersih); `--version` di desktop dan tracker;
  `tracker/window_helper.py` membuka jendela WebKitGTK lewat `python3` distro
  bila `gi` tidak cocok dengan Python bundle, termasuk overlay HUD. Semua spawn
  proses sistem memakai `tracker.paths.system_env()` agar `LD_LIBRARY_PATH`
  bundle tidak bocor.
- **FR-31:** Hotkey global lintas platform tanpa edit config pengguna: satu
  antarmuka aksi (`quick-mark`, `toggle-overlay`, `toggle-click-through`)
  dengan backend per OS/sesi yang dipilih otomatis dan fallback berlapis.
  Backend: Windows **Raw Input** (`RIDEV_INPUTSINK` via `ctypes`) dengan
  fallback `RegisterHotKey`; Linux **evdev** pasif `/dev/input` → X11
  **XRecord** pasif → `XGrabKey`; Linux Wayland **XDG Desktop Portal
  GlobalShortcuts** sebagai fallback; Hyprland bind runtime `hyprctl eval`
  sebagai fast-path opsional; macOS `CGEventTap` (opsional). Default
  `Alt + Q` / `Alt + M` / `Alt + C`, bisa diubah dari UI aplikasi (disimpan di
  data aplikasi), non-consuming bila memungkinkan, bentrok terdeteksi dan
  dilaporkan di UI/`--doctor`. Status uji dan celahnya:
  [`docs/PORTABILITY.md`](PORTABILITY.md).
- **FR-32:** Paritas overlay & deteksi jendela/monitor lintas platform:
  penempatan/pin dan click-through overlay di Windows (Win32 `window.move` +
  keep-above, layered + transparent), X11 (`window.move` + GTK keep-above,
  EWMH/XRandR), dan Wayland non-Hyprland (posisi default yang jujur,
  `placement: "default"`); click-through Windows melaporkan `applied` dengan
  benar; DPI Per-Monitor-V2 (`enable_high_dpi`) dan offset multi-monitor
  diikuti. Deteksi jendela/monitor game memakai backend per OS (`hyprctl`,
  EWMH/XRandR, `EnumWindows`/`EnumDisplayMonitors`), dipakai bersama tracker
  dan overlay, dan dilaporkan `--doctor` (`_check_detection`). **Status:** ada
  di kode + unit test; belum diuji live di Windows/X11/GNOME-KDE.
- **FR-33:** Paket & CI lintas platform: bundle Windows (zip onedir `.exe`,
  `build_bundle.py --windows-zip`, workflow `release-windows.yml`) dengan fitur
  setara arsip Linux; arsip Linux mencatat `MIN_GLIBC` + `build-info.json`
  sehingga glibc yang dijanjikan sesuai build nyata; CI menjalankan matriks
  Linux (`ubuntu-24.04`) + Windows (`windows-latest`). **Status:** workflow dan
  unit test ada; smoke test Windows/integrasi layar (Xvfb, `SendInput`, DBus
  palsu) masih celah.

### 5.5. Asset Pipeline Lokal (`tools/`)
- **FR-13:** Pipeline lokal yang membaca gambar peta dari **sumber eksternal milik pengguna** (hasil stitching tile atau asset pack yang diunduh lokal saat setup), lalu menghasilkan:
  - versi grayscale ter-preprocess untuk CV (ORB dan `matchTemplate`),
  - tile 256×256 px untuk Leaflet (`generate_tiles.py`).
- **FR-14:** Script adapter mengonversi data marker komunitas ke skema internal `markers.json`, termasuk pemetaan **koordinat dunia game → piksel peta**.
- **FR-15:** Folder `assets/` di-`.gitignore`. Repo hanya berisi skrip dan dokumentasi cara menyiapkan aset.

---

## 6. Kebutuhan Non-Fungsional (Target Performa & Akurasi)

| Metrik | Target |
| :--- | :--- |
| **CPU Tracker** | `< 5%` rata-rata pada CPU kelas menengah-bawah di 2 FPS |
| **Latensi tracking** | `< 250 ms` dari gerakan di layar ke pembaruan posisi di peta |
| **Re-lock setelah teleport** | `< 2 detik` |
| **Kestabilan** | Tidak ada lonjakan pin acak saat menu `Esc`, loading, atau cutscene |
| **Memori** | Model CTC 1 MB + ONNX runtime; RSS proses tracker ~100 MB |
| **Akurasi posisi (terukur)** | Error ~3 px chart (~2–3 HUD unit) di Lahai & Mengzhou, hasil validasi ground-truth SIFT |
| **Anggaran OCR** | ~4 ms CPU/frame (1 thread OpenCV, early-exit 2 crop) |
| **Lock rate** **[ASUMSI]** | `> 95%` frame berjalan normal berstatus `LOCKED` dengan posisi benar |
| **False-lock rate** **[ASUMSI]** | `< 1%` frame menampilkan posisi salah dengan status `LOCKED` |
| **Startup** | ~2.5 s (import + muat model) — sekali per proses |
| **Portabilitas** | Fitur setara di Linux (distro/WM/X11/Wayland apa pun) & Windows 10/11; hotkey global jalan tanpa edit config; backend aktif & fallback terlihat di UI/`--doctor` |

**Cara pengukuran:** metrik akurasi dihitung secara offline dengan menjalankan engine pada dataset Phase 0 dan membandingkannya dengan titik *ground truth* manual. Angka target di atas adalah titik awal dan **wajib disesuaikan** setelah melihat hasil nyata.

---

## 7. Roadmap Bertahap

- **Phase 0 (Data Collection & Feasibility):** ✅ selesai. Aset nyata 1920×1080, ROI `(32,23,200,200)`, skala `1.640`; masked template matching lolos gate (skor `0.640`), ORB ditolak.
- **Phase 1 (Foundation):** ✅ selesai. Struktur repo, asset pipeline lokal, `generate_tiles.py`, test peta referensi.
- **Phase 2 (Capture & Calibration):** ✅ selesai untuk `grim` + `mss` + portal window capture (Hyprland/PipeWire); `bettercam` best-effort; kalibrasi ROI + skala manual/dua titik.
- **Phase 3 (CV Engine & Offline Tests):** ✅ selesai. Matcher dua tahap, donut mask, state machine, regression aset nyata.
- **Phase 4 (WebSocket + Web Map MVP):** ✅ selesai. Bridge, UI Leaflet `CRS.Simple` dengan live pin, auto-follow, marker layer/filter/collected.
- **Phase 5 (Mode Koordinat HUD):** ✅ selesai. OCR CTC `X,Y,Z` → affine per chart appsample, 15 chart + 15.547 marker, tile WebP, detektor palet dibuang.
- **Phase 6 (Aplikasi Desktop & Efisiensi):** ✅ selesai di mesin dev. Jendela native pywebview + API kontrol loopback, backend capture `auto` (default platform; portal opt-in), OpenCV 1 thread, frame-diff skip, early-exit voting CTC.
- **Phase 7 (Rilis Lintas Platform):** selesai di Linux, Windows live test
  ditunda. Launcher Linux + ikon (`scripts/install_launcher.py`), bundle Linux
  onedir PyInstaller (`scripts/build_bundle.py`, 480 MB), `mss` X11 diuji live
  (Xwayland rootful), multi-monitor diuji live dengan output virtual Hyprland,
  overlay always-on-top + click-through (`--overlay`, `tracker/overlay.py`),
  dukungan ultrawide/pillarbox (`pillarbox_offsets`, band HUD melebar), hotkey
  quick-mark (`Q`), dan alur update aset (`scripts/update_appsample_assets.py`,
  `docs/ASSETS.md`). Unit test `bettercam`/`mss` Windows ada. (Packaging
  `.exe` Windows menyusul di Phase 9.) Live Windows dan uji dua monitor fisik
  belum dilakukan.
- **Phase 8 (Distribusi Linux):** selesai — versi `0.8.0`. Arsip rilis
  portabel `astral-atlas-0.8.0-linux-x86_64.tar.gz` (~199 MB, build Debian 12,
  glibc ≥ 2.36) + `.sha256`, installer `packaging/install.sh` (pasang/upgrade/
  uninstall/purge, tanpa root, data pengguna dipertahankan), `--doctor`,
  `--browser`, helper WebKitGTK system Python (termasuk overlay HUD),
  `--version`, lisensi MIT (`LICENSE`), workflow CI + rilis GitHub
  (`.github/workflows/`), dan perbaikan isolasi `LD_LIBRARY_PATH` untuk proses
  sistem. Panduan pengguna Linux: `docs/INSTALL.md`; panduan build/rilis:
  `docs/SETUP.md`.
- **Phase 9 (Portabilitas penuh lintas platform — kode selesai, uji live
  tersisa):** hotkey global semua platform + keybind dari UI, penempatan/pin +
  click-through overlay (Hyprland/X11/Windows, posisi default jujur di Wayland
  non-Hyprland), deteksi jendela/monitor (Hyprland/EWMH+XRandR/Win32) yang
  dipakai bersama tracker & overlay, diagnostic `--doctor` (`_check_detection`,
  jendela/browser Windows-aware), DPI Per-Monitor-V2, spec + zip bundle
  Windows (`--windows-zip`, `release-windows.yml`), `MIN_GLIBC`/`build-info`
  untuk arsip Linux, dan CI `windows-latest` **sudah ada di kode + unit test**.
  Tersisa: uji live X11 desktop nyata, Windows, GNOME/KDE Wayland, multi-monitor
  fisik + DPI scaling, serta tes integrasi layar di CI (Xvfb/X11, `SendInput`,
  portal DBus palsu). Acuan: [`docs/PORTABILITY.md`](PORTABILITY.md).
- **Post-MVP:** minimap rotasi (non-Locked North).

---

## 8. Aset, Lisensi & Legal
- Gambar peta Wuthering Waves adalah hak cipta Kuro Games. **Tidak ada gambar peta, ikon, atau aset turunan game yang di-commit ke repo.**
- Aset diperoleh secara lokal oleh pengguna (stitching sendiri atau asset pack terpisah yang diunduh saat setup).
- Data marker memakai sumber komunitas open-source (mis. `Arikatsu/WutheringWaves_Data` atau JSON publik) lewat script adapter.
- **Action item:** cek lisensi setiap sumber data komunitas sebelum dipakai atau didokumentasikan. Marker, ikon, dan metadata di dalamnya bisa saja turunan aset game.
- Kode berlisensi MIT. Arsip rilis publik diambil dari checkout bersih (aset runtime diunduh saat build), memuat aset game Kuro Games tanpa lisensi tambahan dari proyek dan model CTC IMAO (GPL-3.0); RapidOCR tidak disertakan. Rincian sumber, syarat, dan atribusi tiap komponen ada di `docs/ASSETS.md` dan `THIRD_PARTY_NOTICES.md`.
- Dokumentasi repo menyertakan disclaimer: proyek ini tidak berafiliasi dengan Kuro Games.

---

## 9. Arsitektur Teknis (Draft)

| Aspek | Keputusan awal |
| :--- | :--- |
| **Backend** | Python 3.11+ **[ASUMSI]**, dependensi dikelola lewat `pyproject.toml` (mis. `uv` atau `venv`) |
| **Config** | `config.json` (ROI, resolusi kalibrasi, `scale_ratio`, threshold, port, bind address) dengan skema tervalidasi |
| **Logging** | Logging terstruktur ke stdout/file; mode debug opsional menyimpan frame minimap dan hasil match untuk analisis (**default mati**, karena memakan disk) |
| **Frontend** | React + Leaflet `CRS.Simple`, tile lokal di `web/public/tiles` (git-ignored) |
| **Struktur** | `tracker/capture`, `tracker/cv`, `tracker/server.py`, `web/`, `tools/`, `tests/`, `assets/` (git-ignored), `docs/` |

---

## 10. Risiko & Mitigasi

| Risiko | Dampak | Mitigasi |
| :--- | :--- | :--- |
| Gaya visual minimap berbeda dari peta dunia sehingga matching gagal | Tinggi | Phase 0 gate: masked template matching lolos (skor 0.640); ORB ditolak berbasis bukti |
| Skala salah atau berubah (resolusi/HUD scale) | Tinggi | Binding kalibrasi ke resolusi; wajib kalibrasi ulang; fallback 2 titik |
| Update game mengubah tampilan minimap atau peta | Sedang | Dataset regression; script regenerasi aset; kalibrasi ulang |
| Capture Wayland butuh izin portal atau berbeda per compositor | Sedang | `grim` default; backend portal window capture opsional (Hyprland diuji); abstraksi backend |
| Game berhenti render saat tidak fokus (window capture) | Sedang | Pertahankan posisi terakhir; arahkan pengguna kembali ke window game; deteksi frame stale di Phase 5 |
| Area berulang/tekstur mirip menyebabkan false-lock | Sedang | Distance gating; confidence threshold; metrik false-lock di test |
| Lisensi data komunitas tidak jelas | Sedang | Cek lisensi; adapter tanpa menyalin data ke repo |
| Aset peta tidak tersedia/berkualitas rendah | Sedang | Phase 0 memverifikasi sumber peta sebelum investasi lanjut |
| CPU melebihi target | Rendah | Frame-diff skip; matching lokal terbatas; peta downscaled untuk global search |
| Pin melompat saat transisi (menu/loading) | Sedang | State `PAUSED`/`LOST_LOCK`; gating; test dengan rekaman transisi |
| Gambar peta pengguna mengandung HUD game / label besar | Sedang | Dokumentasikan pemilihan gambar peta yang bersih; UI tidak menimpa data marker |
| Panel HUD menutupi sebagian peta di layar kecil | Rendah | Auto-follow memusatkan pin; drawer mobile dengan scrim dan tab |
| Backend fitur (hotkey/overlay/monitor) terikat satu compositor atau mesin dev | Tinggi | Kontrak fitur netral platform + backend per OS/sesi dengan fallback; Hyprland hanya fast-path; CI matriks OS; status terlihat di UI/`--doctor` (`docs/PORTABILITY.md`) |

---

## 11. Strategi Pengujian
- **Unit test sintetis:** crop dari peta referensi dengan noise, blur, dan perubahan skala/kontras untuk menguji matcher.
- **Regression test nyata:** frame minimap dari dataset Phase 0 dengan *ground truth*; menghasilkan laporan error (median, p95), lock rate, false-lock rate.
- **Skenario khusus:** menu `Esc`, loading screen, teleport, cutscene, masuk gua/domain.
- **Benchmark performa:** CPU dan latensi pada mesin referensi (1920×1080, Hyprland).

---

## 12. Pertanyaan Terbuka
1. Sumber spesifik gambar peta 1 region (stitching sendiri atau asset pack mana) dan lisensinya.
2. Apakah game dijalankan lewat Proton/Wine di Hyprland? Ini mempengaruhi perilaku window dan capture. Perlu dikonfirmasi saat Phase 2.
3. Angka target akurasi final untuk multi-frame, teleport, dan area gua (Phase 5).
4. Resolusi apa saja yang wajib divalidasi sebelum rilis publik (mis. 1080p, 1440p, 4K, ultrawide)? Baseline baru divalidasi di 1080p.
5. Siapa yang menguji di Windows dan X11/GNOME/KDE? Tanpa mesin atau penguji, backend tersebut statusnya hanya best-effort.
6. Apakah repo perlu CI (mis. GitHub Actions) yang menjalankan test CV offline di Linux dan Windows untuk menjaga kompatibilitas lintas platform?
