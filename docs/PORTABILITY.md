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
| **Windows 10/11** | `bettercam` (DXGI), fallback `mss` (**ada**, unit test) | **ada (unit test):** Raw Input (`RIDEV_INPUTSINK`) via `ctypes`; fallback `RegisterHotKey` | **target:** posisi lewat API jendela Win32, topmost, click-through `WS_EX_LAYERED \| WS_EX_TRANSPARENT`; DPI-aware | **target:** `EnumWindows`/Win32 + monitor API | **target:** bundle `.exe` (PyInstaller) | belum diuji live; belum ada `.exe` |
| **Linux X11 (distro/WM apa pun)** | `mss` (**ada**, diuji via Xwayland rootful) | **ada (unit test):** XRecord pasif via `ctypes`; fallback `XGrabKey` | **target:** posisi/pin lewat WM/EWMH + GTK keep-above; click-through `Gdk.set_pass_through` (**ada** untuk GTK) | **target:** EWMH `_NET_ACTIVE_WINDOW`/client list; monitor lewat XRandR | bundle Linux **ada** | perlu penguji X11 nyata |
| **Linux Wayland — GNOME/KDE** | `portal` (opt-in, **ada**; butuh system Python `dbus`/GStreamer) | **ada (sebagian):** evdev pasif `/dev/input` (diuji live di Hyprland) + XDG Desktop Portal `GlobalShortcuts` (registrasi live di Hyprland; dialog GNOME/KDE belum diuji) | **target:** Wayland tidak mengizinkan posisi klien; gunakan protokol/portal atau fallback posisi default; click-through GTK **ada** | **target:** portal/DBus atau evdev + API desktop; bukan `hyprctl` | bundle Linux **ada** | belum diuji live |
| **Linux Wayland — wlroots (Sway, Hyprland)** | `grim` (**ada**, diuji di Hyprland); `portal` opt-in | **ada + teruji (Hyprland):** evdev pasif (tanpa grab, live), bind runtime `hyprctl eval` fast-path (live), portal `GlobalShortcuts` (registrasi live); Sway belum diuji | **ada (Hyprland):** float/resize/move/pin via `hyprctl`; click-through GTK **ada**. Sway/ lainnya **target** | **ada (Hyprland):** `hyprctl clients/monitors`; Sway/lainnya **target** | bundle Linux **ada** | diuji penuh hanya di Hyprland |
| **macOS** (opsional) | `mss` (portable fallback) | **target:** `CGEventTap` (izin Accessibility) | **target:** level jendela + click-through | **target:** Quartz window list | belum ada | belum ditargetkan untuk rilis |

Catatan: baris "target" sengaja ditulis jujur — kode hari ini belum memenuhinya.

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

- **Penempatan & pin:** di Hyprland lewat `hyprctl`; X11/Windows lewat API
  jendela OS; Wayland non-Hyprland tidak mengizinkan klien memposisikan diri
  sendiri — gunakan protokol yang tersedia atau posisi default, dan jangan
  mengklaim "kanan-atas monitor game" kalau compositor tidak mendukung.
- **Click-through:** GTK `Gdk.Window.set_pass_through` (Linux) dan Win32
  extended window styles (Windows) di balik antarmuka yang sama. Kalau backend
  tidak mendukung, status `applied: false` harus terlihat di UI.
- **Monitor game:** backend deteksi jendela per OS: `hyprctl` (Hyprland),
  EWMH/XRandR (X11), portal/DRM/evdev + API desktop (Wayland lain), Win32
  `EnumWindows` + monitor API (Windows). Overlay dan tracker memakai hasil
  deteksi yang sama.
- **DPI & multi-monitor:** koordinat overlay dan capture harus mengikuti skala
  DPI OS (Windows 125%/150%, Wayland fractional scale) dan offset monitor.

## 5. Capture, Paket, dan CI

- Setiap backend capture berada di balik antarmuka `CaptureBackend` dan
  dipilih `auto` sesuai OS/sesi; `grim` hanya untuk wlroots, `portal` untuk
  Wayland non-wlroots, `mss` untuk X11/fallback, `bettercam`/`mss` untuk
  Windows.
- Paket rilis harus tersedia untuk **Linux (arsip portabel, distro apa pun
  dengan glibc memadai)** dan **Windows (`.exe`/bundle onedir)**. Arsip Linux
  tidak boleh menjanjikan glibc lebih lama daripada yang benar-benar dipakai
  saat build.
- **CI matriks:** Linux (Ubuntu + minimal satu distro keluarga lain bila
  memungkinkan) dan **Windows**. Tes backend hotkey/overlay/capture yang tidak
  butuh layar di-unit-test; tes integrasi memakai Xvfb (X11), `SendInput`
  (Windows), dan portal DBus palsu (Wayland).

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
- Click-through Windows sudah ada di kode (layered + transparent) dan opacity
  lintas platform, tetapi belum diuji live di Windows.
- Penempatan/pin overlay dan deteksi monitor/jendela game masih bergantung
  `hyprctl`/Hyprland untuk jalur Wayland; backend X11/Windows/portal belum ada.
- Belum ada bundle Windows; build CI memakai `--host-fallback` sehingga glibc
  arsip mengikuti runner, bukan jaminan Debian 12.
- Wayland GNOME/KDE, X11 desktop nyata, multi-monitor fisik, dan DPI scaling
  Windows belum diuji live.
- CI baru Ubuntu; belum ada job Windows dan belum ada tes E2E overlay/hotkey
  di CI.
