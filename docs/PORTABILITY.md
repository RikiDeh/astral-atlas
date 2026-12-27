# Portabilitas Lintas Platform

Dokumen ini adalah acuan produk untuk memastikan Astral Atlas bisa dipakai
orang di **distro Linux apa pun, WM/compositor apa pun, X11 maupun Wayland,
dan Windows 10/11** — dengan fitur yang sama, tanpa harus mengedit config
sistem, dan tanpa mengasumsikan mesin dev (CachyOS + Hyprland, 1920×1080).

Mesin dev hanya **referensi pengujian**, bukan batasan produk.

## 1. Prinsip

1. **Fitur adalah kontrak yang sama.** Hotkey global, overlay mini-map
   (follow, drag, resize, click-through), deteksi monitor/jendela game,
   capture pasif, OCR, quick-mark, dan tray/launcher harus tersedia di semua
   platform target. Yang berbeda hanya backend pencapaiannya.
2. **Tidak ada platform yang jadi satu-satunya jalan.** Backend khusus
   compositor (mis. bind runtime Hyprland) hanya boleh menjadi fast-path
   opsional, bukan syarat fitur berjalan.
3. **Zero-config untuk pengguna.** Tidak ada kewajiban mengedit config WM,
   compositor, atau registry untuk memakai fitur (termasuk keybind). Kalau
   sebuah backend butuh izin sekali (mis. dialog portal atau izin
   Accessibility), itu harus lewat UI/dialog sistem, bukan edit file.
4. **Pilih otomatis + fallback berlapis.** Aplikasi mendeteksi OS/sesi saat
   start, memilih backend pertama yang tersedia, lalu jatuh ke backend
   berikutnya. Kegagalan satu backend tidak mematikan fitur lain.
5. **Status terlihat.** UI (panel overlay / `--doctor`) melaporkan backend
   yang aktif, hotkey yang terdaftar, dan alasan fallback/bentrok. Tidak boleh
   gagal diam-diam.
6. **Bukan hardcode laptop dev.** Tidak ada path, nama monitor, nama WM,
   kelas jendela, atau ukuran layar yang di-hardcode. Semua lewat deteksi,
   config aplikasi, atau flag eksplisit.
7. **Peka anti-cheat di semua platform.** Capture, hotkey, dan overlay tetap
   pasif: tanpa membaca memori game, tanpa menyuntik DLL, tanpa input
   automation, dan tanpa merebut input dari game bila bisa.

## 2. Matriks Paritas Target

Keterangan status: **ada** = sudah diimplementasikan; **sebagian** = hanya
jalur tertentu; **target** = sudah dirancang tapi belum ada kodenya;
**teruji** = sudah diuji live di mesin asli.

| Platform | Capture | Hotkey global | Overlay (posisi/pin/click-through) | Deteksi jendela & monitor game | Paket/rilis | Status uji |
| :--- | :--- | :--- | :--- | :--- | :--- | :--- |
| **Windows 10/11** | `bettercam` (DXGI), fallback `mss` (**ada**, unit test) | **ada di kode (unit test):** Raw Input (`RIDEV_INPUTSINK`) via `ctypes`; fallback `RegisterHotKey` | **ada di kode (unit test):** posisi/pin lewat API jendela Win32 (`window.move` + keep-above), click-through `WS_EX_LAYERED \| WS_EX_TRANSPARENT`, DPI Per-Monitor-V2 | **ada di kode (unit test):** `EnumWindows` + `WM_CLASS`/nama monitor + overlap monitor; monitor `EnumDisplayMonitors` | **ada di kode:** spec Windows (WinForms/WebView2, opsional `bettercam`), `build_bundle.py --windows-zip`, workflow `release-windows.yml` | belum diuji live; CI `windows-latest` menjalankan unit test |
| **Linux X11 (distro/WM apa pun)** | `mss` (**ada**, diuji via Xwayland rootful) | **ada di kode (unit test):** XRecord pasif via `ctypes`; fallback `XGrabKey` | **ada di kode (unit test):** posisi lewat `window.move` + GTK keep-above (pin Hyprland dilewati); click-through `Gdk.set_pass_through` (**ada**) | **ada di kode (unit test):** EWMH `_NET_CLIENT_LIST` + `WM_CLASS` + overlap monitor; monitor lewat `xrandr --listmonitors` (query Xwayland rootful diuji) | bundle Linux ada (`MIN_GLIBC` dicatat) | perlu penguji X11 desktop nyata |
| **Linux Wayland — GNOME/KDE** | `portal` (opt-in, **ada**; butuh system Python `dbus`/GStreamer) | **ada (sebagian):** evdev pasif `/dev/input` (live) + XDG Desktop Portal `GlobalShortcuts` (registrasi live di Hyprland; dialog GNOME/KDE belum diuji) | **sebagian:** posisi default compositor dilaporkan jujur (`placement: "default"`), click-through GTK **ada**; posisi/pin via protokol/portal belum ada | **belum ada backend query jendela** (hasil `unknown`, tidak mengklaim); monitor non-Hyprland kosong | bundle Linux ada | belum diuji live |
| **Linux Wayland — wlroots (Sway, Hyprland)** | `grim` (**ada**, diuji di Hyprland); `portal` opt-in | **ada + teruji (Hyprland):** evdev pasif (tanpa grab, live), bind runtime `hyprctl eval` fast-path (live), portal `GlobalShortcuts` (registrasi live); Sway belum diuji | **ada (Hyprland):** float/resize/move/pin via `hyprctl` (`placement: "hyprland"`); click-through GTK **ada**. Sway/lainnya jatuh ke posisi default jujur | **ada (Hyprland):** `hyprctl clients/monitors`; Sway/lainnya belum ada query (hasil `unknown`) | bundle Linux ada (`MIN_GLIBC` dicatat) | diuji penuh hanya di Hyprland |
| **macOS** (opsional) | `mss` (portable fallback) | **target:** `CGEventTap` (izin Accessibility) | **target:** level jendela + click-through | **target:** Quartz window list | belum ada | belum ditargetkan untuk rilis |

Catatan: status **"ada di kode"** berarti sudah diimplementasikan dan
di-unit-test, tetapi **belum diuji live** di mesin aslinya. Status "target"
berarti kodenya belum ada.

## 3. Desain Hotkey Global Lintas Platform

Satu antarmuka (`start/stop/status`, event aksi `quick-mark`,
`toggle-overlay`, `toggle-click-through`) dengan backend yang dipilih
otomatis:

| Platform | Backend utama | Fallback | Sifat |
| :--- | :--- | :--- | :--- |
| Windows 10/11 | **Raw Input** (`RIDEV_INPUTSINK`) pada hidden message window via `ctypes` | `RegisterHotKey` | Pasif, tanpa admin, tidak merebut tombol dari game, jalan walau game fokus |
| Linux X11 | **XRecord** raw listener via `ctypes` | `XGrabKey` (bentrok dilaporkan) | Pasif lintas WM/distro; tanpa edit config |
| Linux Wayland (semua compositor) | **evdev** pasif `/dev/input` (tanpa dialog, tanpa grab) | **XDG Desktop Portal GlobalShortcuts** (izin sekali lewat dialog) | evdev tidak merebut tombol; portal = fallback standar lintas compositor saat `/dev/input` tidak terbaca |
| Hyprland | Bind runtime `hyprctl eval` | evdev / portal | Hanya fast-path opsional; sudah ada dan tidak menulis config |
| macOS | `CGEventTap` | — | Butuh izin Accessibility |

Aturan perilaku:

- **Keys default:** `Alt + Q` (quick-mark), `Alt + M` (toggle overlay),
  `Alt + C` (toggle click-through). `Q` polos tetap berfungsi di dalam jendela
  aplikasi. Kombinasi default dipilih agar tidak bentrok dengan tombol game.
- **Bisa diubah dari UI aplikasi**, tersimpan di data aplikasi (bukan file
  config WM/compositor). Mengubah keybind tidak boleh menuntut restart atau
  edit manual.
- **Non-consuming bila memungkinkan:** evdev tanpa grab, Raw Input, dan
  XRecord tidak menghilangkan tombol dari game. Portal/XGrabKey/RegisterHotKey
  dapat memakai tombol, jadi tombol default harus aman untuk game.
- **Bentrok terdeteksi otomatis:** kalau kombinasi sudah dipakai program lain,
  backend mencoba memberi tahu di UI dan tidak menimpa diam-diam.
- **Graceful degradation:** kalau tidak ada backend global yang tersedia,
  hotkey in-app tetap jalan dan UI menjelaskan bahwa hotkey global tidak aktif
  (bukan crash atau fitur menghilang tanpa pesan).
- **Izin:** `/dev/input` di Linux bisa tidak terbaca oleh user biasa di
  sebagian distro. Karena itu evdev bukan satu-satunya backend; installer/UI
  boleh menawarkan aturan udev atau izin logind tanpa mewajibkan edit manual.
- **Flag bantu:** `--no-hotkeys` untuk mematikan seluruh hotkey global.

## 4. Overlay & Deteksi Jendela Lintas Platform

- **Penempatan & pin:** di Hyprland lewat `hyprctl` (`status.placement =
  "hyprland"`). X11/Windows memakai `window.move` + GTK/WinForms keep-above
  (`"window"`), dengan geometri monitor dari XRandR / Win32. Wayland
  non-Hyprland tidak mengizinkan klien memposisikan diri sendiri: overlay
  memakai posisi default compositor dan melaporkan `"default"` apa adanya (UI
  tidak mengklaim "kanan-atas monitor game").
- **Click-through:** GTK `Gdk.Window.set_pass_through` (Linux) dan Win32
  extended window styles `WS_EX_LAYERED | WS_EX_TRANSPARENT` (Windows, ada di
  kode) di balik antarmuka yang sama. Kalau backend tidak mendukung, status
  `applied: false` terlihat di UI.
- **Monitor game:** backend deteksi jendela per OS: `hyprctl` (Hyprland),
  EWMH `_NET_CLIENT_LIST` + `WM_CLASS` + overlap monitor dan XRandR `xrandr
  --list-monitors` (X11), Win32 `EnumWindows` + `EnumDisplayMonitors`
  (Windows). Wayland non-Hyprland belum punya backend query dan melaporkan
  `unknown` (gate tidak memblokir capture). Overlay dan tracker memakai hasil
  deteksi yang sama; `--doctor` menampilkan sumber deteksi yang aktif.
- **DPI & multi-monitor:** koordinat overlay dan capture mengikuti skala DPI
  OS (Windows 125%/150% lewat `enable_high_dpi()` Per-Monitor-V2, offset
  monitor dari backend monitor platform). Wayland fractional scale di luar
  Hyprland belum ditangani.

## 5. Capture, Paket, dan CI

- Setiap backend capture berada di balik antarmuka `CaptureBackend` dan
  dipilih `auto` sesuai OS/sesi; `grim` hanya untuk wlroots, `portal` untuk
  Wayland non-wlroots, `mss` untuk X11/fallback, `bettercam`/`mss` untuk
  Windows.
- Paket rilis harus tersedia untuk **Linux (arsip portabel, distro apa pun
  dengan glibc memadai)** dan **Windows (`.exe`/bundle onedir)**. Arsip Linux
  tidak boleh menjanjikan glibc lebih lama daripada yang benar-benar dipakai
  saat build: `build_bundle.py` mencatat builder di `_internal/build-info.json`,
  `build_release.py` mengisi `MIN_GLIBC` dengan versi glibc nyata dari ELF
  bundle, dan README mengambil deskripsi build dari data itu (build container
  Debian 12 vs `--host-fallback`). Bundle Windows adalah zip onedir
  (`scripts/build_bundle.py --windows-zip`) + `.sha256` yang dibangun native di
  Windows (PyInstaller tidak di-cross-compile dari Linux).
- **CI matriks:** Linux (Ubuntu) dan **Windows** (`windows-latest`). Tes
  backend hotkey/overlay/capture yang tidak butuh layar di-unit-test; tes
  khusus POSIX/Linux di-skip di Windows. Workflow `release-linux.yml` dan
  `release-windows.yml` membangun arsip di tag `v*`. Tes integrasi layar
  (Xvfb/X11, `SendInput` Windows, portal DBus palsu) masih celah.

## 6. Kriteria Selesai Portabilitas

Sebuah fitur baru dianggap selesai kalau:

1. Ada antarmuka netral platform dan minimal satu backend untuk setiap OS
   target.
2. Setiap platform punya fallback yang jelas dan status yang bisa dilihat
   pengguna.
3. Tidak menuntut edit config WM/compositor/OS dari pengguna.
4. Ada tes otomatis untuk logika netral platform dan CI menjalankan matriks OS.
5. Diuji live minimal di satu sesi nyata per jenis platform (X11, Wayland
   wlroots, Wayland GNOME/KDE, Windows) sebelum diklaim didukung.
6. Dokumentasi menyebut status sebenarnya (ada / sebagian / target), bukan
   hanya kondisi mesin dev.

## 7. Celah yang Diketahui Saat Ini

- Hotkey global sudah punya backend untuk semua platform target (evdev,
  XRecord/XGrabKey, portal, Hyprland, Raw Input/RegisterHotKey) dan keybind
  bisa diubah dari UI (tersimpan di data aplikasi). Yang **belum diuji live**:
  X11 nyata (XRecord/XGrabKey), Windows (Raw Input/RegisterHotKey), dan dialog
  portal GNOME/KDE. Diuji live sejauh ini: evdev, Hyprland fast-path, dan
  registrasi portal di Hyprland.
- **Belum diuji live (kode + unit test sudah ada):** Windows (Raw
  Input/RegisterHotKey, `EnumWindows`/`EnumDisplayMonitors`, penempatan/pin,
  click-through `WS_EX_LAYERED | WS_EX_TRANSPARENT`, DPI Per-Monitor-V2, bundle
  `.exe`), X11 desktop nyata (XRecord/XGrabKey, EWMH, XRandR, `window.move`),
  dan dialog portal GNOME/KDE. Diuji live sejauh ini: evdev, Hyprland
  fast-path, registrasi portal di Hyprland, query EWMH/XRandR lewat Xwayland
  rootful, dan `mss` X11.
- **GNOME/KDE Wayland:** posisi/pin overlay belum ada (pakai posisi default
  yang dilaporkan `placement: "default"`) dan deteksi jendela/monitor game
  belum punya backend (hasil `unknown`/kosong). Capture `portal` tetap opt-in.
- **Bundle Windows belum pernah dibangun/diuji nyata:** spec, zip packaging,
  workflow `release-windows.yml`, dan unit test ada; build native + smoke test
  baru akan terbukti di CI/Windows asli.
- **glibc Linux:** build rilis default memakai container Debian 12, tetapi CI
  boleh jatuh ke `--host-fallback`; `MIN_GLIBC` + README sekarang melaporkan
  glibc sebenarnya, bukan janji 2.36 tetap.
- **Belum ada tes E2E/integrasi layar di CI** (Xvfb/X11, `SendInput` Windows,
  portal DBus palsu), dan multi-monitor fisik + DPI scaling 125%/150% belum
  diuji.
