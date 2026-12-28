# Instalasi Linux (arsip rilis)

Panduan ini untuk pengguna Linux yang ingin memakai Astral Atlas **tanpa
checkout repo, tanpa venv, dan tanpa Node.js**. Semua yang dibutuhkan aplikasi
sudah ada di dalam arsip rilis; dependensi sistem (WebKitGTK, `grim`, dll.)
dipasang lewat package manager distro.

> Ringkas: ekstrak arsip → `./install.sh` → `astral-atlas --doctor` → buka
> **Astral Atlas** dari menu aplikasi.

> Panduan ini khusus arsip rilis Linux. Target produknya adalah fitur setara di
> distro Linux apa pun (X11/Wayland, WM/compositor apa pun) dan Windows 10/11
> tanpa mengedit config pengguna; matriks backend dan celah saat ini ada di
> [`PORTABILITY.md`](PORTABILITY.md).

## 1. Prasyarat

| Kebutuhan | Wajib? | Arch / CachyOS | Debian / Ubuntu | Fedora | openSUSE |
| :--- | :--- | :--- | :--- | :--- | :--- |
| glibc ≥ 2.36 (cek `MIN_GLIBC` di arsip; build host bisa lebih baru) | ya | — | — | — | — |
| Jendela native (WebKitGTK 4.1 + PyGObject) | disarankan | `webkit2gtk-4.1 python-gobject` | `gir1.2-webkit2-4.1 python3-gi` | `webkit2gtk4.1 python3-gobject` | `webkit2gtk4.1 python3-gobject-Gtk` |
| Capture Wayland wlroots/Hyprland (`grim`) | ya untuk Wayland | `grim` | `grim` | `grim` | `grim` |
| `hyprctl` (hanya Hyprland, untuk gate + pilih monitor) | opsional | `hyprland` | `hyprland` | `hyprland` | — |
| Capture portal (opsional, `--backend portal`) | opsional | `xdg-desktop-portal-hyprland pipewire gst-plugin-pipewire gst-plugins-base python-dbus python-gobject` | `xdg-desktop-portal pipewire gstreamer1.0-pipewire python3-dbus python3-gi` | `xdg-desktop-portal pipewire pipewire-gstreamer python3-dbus python3-gobject` | `xdg-desktop-portal pipewire gstreamer-plugins-pipewire python3-dbus-python python3-gobject` |
| `xdg-open` / `notify-send` | opsional | `xdg-utils libnotify` | `xdg-utils libnotify-bin` | `xdg-utils libnotify` | `xdg-utils libnotify-tools` |

Perintah cepat:

```bash
# Arch / CachyOS / Manjaro
sudo pacman -S --needed webkit2gtk-4.1 python-gobject grim xdg-utils libnotify

# Debian / Ubuntu / Mint
sudo apt install gir1.2-webkit2-4.1 python3-gi grim xdg-utils libnotify-bin

# Fedora
sudo dnf install webkit2gtk4.1 python3-gobject grim xdg-utils libnotify

# openSUSE
sudo zypper install webkit2gtk4.1 python3-gobject-Gtk grim xdg-utils libnotify-tools
```

`astral-atlas --doctor` akan memberi perintah yang sesuai dengan distro Anda
bila ada yang kurang.

## 2. Unduh, verifikasi, ekstrak

```bash
sha256sum -c astral-atlas-0.8.0-linux-x86_64.tar.gz.sha256
tar -xzf astral-atlas-0.8.0-linux-x86_64.tar.gz
cd astral-atlas-0.8.0-linux-x86_64
```

Isi arsip:

```
AstralAtlas/            bundle onedir (executable + _internal/)
icons/                  ikon hicolor 16–512 px + SVG
install.sh              installer/uninstaller untuk user biasa
README.txt              ringkasan cepat
LICENSE                 lisensi MIT untuk kode Astral Atlas
ASSETS.md               sumber & lisensi aset/komponen pihak ketiga
THIRD_PARTY_NOTICES.md  pemberitahuan lisensi pihak ketiga
VERSION                 versi rilis
MIN_GLIBC               glibc minimum yang benar-benar dipakai (bila terdeteksi)
```

## 3. Pasang

```bash
./install.sh
```

Tanpa root. Installer akan:

- menyalin bundle ke `~/.local/opt/astral-atlas/` (tidak menimpa data pengguna);
- membuat perintah `~/.local/bin/astral-atlas`;
- memasang `~/.local/share/applications/astral-atlas.desktop` dan ikon
  `astral-atlas` ke `~/.local/share/icons/hicolor/` (divalidasi dengan
  `desktop-file-validate` bila ada);
- me-refresh cache menu/ikon (best-effort).

Opsi lain (lihat `./install.sh --help`):

| Opsi | Fungsi |
| :--- | :--- |
| `--prefix DIR` | folder aplikasi (default `~/.local/opt/astral-atlas`) |
| `--bin-dir DIR` | folder wrapper `astral-atlas` (default `~/.local/bin`) |
| `--applications-dir DIR` | folder `.desktop` (default `~/.local/share/applications`) |
| `--icons-dir DIR` | root tema ikon hicolor (default `~/.local/share/icons`) |
| `--no-desktop` | jangan pasang launcher/ikon |
| `--no-bin` | jangan pasang wrapper PATH |
| `--dry-run` | tampilkan rencana tanpa menulis apa pun |
| `--uninstall` | hapus aplikasi, wrapper, launcher, dan ikon |
| `--purge` | dengan `--uninstall`: hapus juga data pengguna |

Pastikan `~/.local/bin` ada di `PATH` agar `astral-atlas` bisa dipanggil dari
terminal. Launcher menu tetap bekerja tanpa itu.

## 4. Periksa & jalankan

```bash
astral-atlas --doctor      # sesi, capture, jendela, browser cadangan, aset
astral-atlas --version
astral-atlas               # buka jendela native
astral-atlas --overlay     # buka jendela + mini-map overlay
```

Di menu aplikasi juga tersedia aksi **Open Mini-map Overlay** (klik kanan ikon
Astral Atlas) yang menjalankan `--overlay`. Tombol **Show overlay** di panel
*Capture process* dan hotkey `Alt + M` tetap bisa dipakai kapan saja.

Kemudian buka game, tekan **Start tracker** di panel *Capture process*, dan
pindahkan karakter — peta tidak akan berpindah sampai Anda menekan
**Follow player**, **Find player**, atau **Center me**.

### Fallback jendela

Urutan yang dicoba saat `astral-atlas` dijalankan:

1. **pywebview bawaan bundle** (jendela WebKitGTK, termasuk opsi `--overlay`).
2. **Helper WebKitGTK sistem** (`tracker/window_helper.py`) dijalankan dengan
   `python3` distro bila `gi` tidak cocok dengan Python di dalam bundle. Jendela
   tetap native, termasuk overlay HUD (`--overlay` / tombol **Show overlay** di
   panel *Capture process*): helper membuat jendela frameless always-on-top,
   `hyprctl` memindahkan + mem-pin-nya ke monitor game, dan click-through memakai
   `Gdk.Window.set_pass_through`.
3. **`--browser`** — buka UI di browser sistem (xdg-open). Tidak butuh WebKitGTK
   atau PyGObject sama sekali. Overlay hanya tersedia di jendela native.

```bash
astral-atlas --browser        # paksa mode browser
astral-atlas --headless       # cetak URL UI dan layani tanpa jendela
```

Jika Anda ingin memilih interpreter lain untuk helper, set
`WUWA_WINDOW_PYTHON=/path/ke/python3`.

## 5. Data pengguna & upgrade

- Data pengguna (tanda *found* di `collected.json`, pengaturan overlay/hotkey,
  peta aktif, cookie/localStorage) ada di `~/.local/share/astral-atlas/` dan
  **dipertahankan** saat upgrade maupun uninstall biasa.
- Upgrade: ekstrak arsip versi baru lalu jalankan `./install.sh` lagi.
- Uninstall: `~/.local/opt/astral-atlas/install.sh --uninstall`
  (tambahkan `--purge` untuk menghapus data pengguna juga).

## 6. Compositor & capture

| Sesi | Backend `auto` | Catatan |
| :--- | :--- | :--- |
| Hyprland / Sway (Wayland wlroots) | `grim` | Diuji penuh. `hyprctl` dipakai untuk gate "game terlihat" dan memilih monitor. |
| Wayland GNOME / KDE | `portal` | Opt-in `--backend portal`; pilih window game di dialog share pertama kali. |
| X11 | `mss` | `mss` sudah dibundel; butuh sesi X11 nyata (Xwayland rootful OK). |

- `--output NAMA_MONITOR` memilih monitor `grim` (berguna bila `hyprctl` tidak ada).
- `--game-class token1,token2` atau env `WUWA_GAME_CLASSES` mengganti token class
  window game untuk visibility gate (default `steam_app_,wuthering,client-win64`).
- `--backend grim|portal|mss` memaksa backend tertentu.

Capture hanya screen capture pasif + OCR. Tidak ada pembacaan memori proses
game, injeksi DLL, input automation, atau hook.

## 7. Troubleshooting

| Gejala | Solusi |
| :--- | :--- |
| `WebKitGTK/PyGObject tidak ditemukan` | Pasang paket WebKitGTK + PyGObject (tabel di atas), lalu jalankan `astral-atlas --doctor`. Sementara itu pakai `astral-atlas --browser`. |
| Jendela tidak muncul saat dibuka dari menu | Jalankan `astral-atlas` dari terminal untuk melihat pesan; atau `astral-atlas --doctor`. Bila `notify-send` terpasang, kegagalan juga muncul sebagai notifikasi. |
| `--overlay` tidak muncul | Overlay butuh jendela native (pywebview atau helper WebKitGTK); di mode `--browser` overlay memang tidak tersedia. Di Hyprland overlay diposisikan/di-pin lewat `hyprctl`; di X11 diposisikan lewat `window.move`; di Wayland non-Hyprland overlay memakai posisi default compositor (`placement: "default"`, dijelaskan di panel). |
| Tracker `PAUSED` saat game di workspace lain | Itu perilaku yang diinginkan: capture Wayland hanya melihat layar yang tampil. Gate `hyprctl` menghentikan capture agar hemat CPU. |
| `--backend portal` gagal | Pasang xdg-desktop-portal + backend compositor, PipeWire, GStreamer `pipewiresrc`, dan system `python3` dengan `dbus` + PyGObject. |
| `glibc` terlalu lama (`GLIBC_2.36 not found`) | Bundle rilis dibangun di Debian 12 untuk glibc ≥ 2.36. Cek `cat MIN_GLIBC` di folder arsip: bila build memakai `--host-fallback`, angka itu menunjukkan glibc minimum yang sebenarnya. Perbarui distro atau minta build untuk distro Anda. |
| `xdg-open`/browser tidak terbuka | Pastikan `xdg-utils` terpasang; `--headless` mencetak URL untuk dibuka manual. |
| Overlay tidak bisa di-drag | Drag di area peta mem-pan peta; geser jendela lewat strip border tipis di tepi mini-map, dan resize lewat grip sudut kanan-bawah (min. 220×160). Saat click-through aktif, drag di mana saja memindahkan jendela. Jangan pakai `--browser` untuk overlay. |
| Mini-map tidak mengikuti pemain | Kamu baru saja pan/zoom manual: ikuti lagi otomatis setelah ~6 detik, atau tekan **Follow**. Tombol berubah `Following` (mint) ↔ `Follow` (amber). |
| Marker di mini-map terlalu sedikit | Mini-map menggambar marker terdekat saja (maks 160, prioritas waypoint/chest/boss) agar tetap ringan di atas game. Zoom in untuk melihat sekitar pemain, atau buka jendela utama untuk daftar lengkap. |
| Port UI bentrok | Aplikasi otomatis memilih port bebas berikutnya; origin tetap `127.0.0.1` dan hanya loopback. |

## 8. Publikasi & CI (untuk maintainer)

Repo ini menyertakan workflow GitHub Actions di `.github/workflows/`:

- `ci.yml` — `ruff check .`, `pytest -q` di Python 3.11–3.13 + job
  `windows-latest`, `bash -n` + `shellcheck` untuk `packaging/install.sh`, tes
  installer, dan build UI Vite.
- `release-linux.yml` — dipicu tag `v*` (atau manual): mengambil aset runtime
  dari sumber publik (`fetch_ctc_model.py`, `import_kuro_assets.py`,
  `update_appsample_assets.py --run`, `npm run build`), membangun arsip di
  container Debian 12 (atau `--host-fallback` dengan `MIN_GLIBC` sesuai build)
  lewat `scripts/build_release.py`, smoke test install/uninstall di HOME
  sementara, mengunggah artefak, dan melampirkan `.tar.gz` + `.sha256` ke
  GitHub Release.
- `release-windows.yml` — dipicu tag `v*` (atau manual): menyiapkan aset
  runtime yang sama di `windows-latest`, memasang `bettercam` opsional,
  membangun zip onedir lewat `scripts/build_bundle.py --no-web-build
  --windows-zip`, memverifikasi SHA-256 + `AstralAtlas.exe --version/--help`,
  mengunggah artefak, dan melampirkan `.zip` + `.sha256` ke GitHub Release.

Langkah rilis manual (tanpa CI):

```bash
git tag -a v0.8.0 -m "Astral Atlas 0.8.0"
git push origin master v0.8.0
```

Lisensi kode: MIT (`LICENSE`). Model CTC GPL-3.0 dan aset game Kuro Games
tetap terikat lisensinya masing-masing (lihat [`docs/ASSETS.md`](ASSETS.md)).

## 9. Catatan rilis & lisensi

- Kode Astral Atlas berlisensi MIT (`LICENSE`). Bundle Linux berisi aset
  marker/tile pihak ketiga (hak cipta Kuro Games; tanpa lisensi dari proyek ini)
  dan model CTC (GPL-3.0, dari IMAO) yang diambil dari sumber publik saat build.
  Rincian sumber, syarat, dan atribusi ada di [`ASSETS.md`](ASSETS.md) dan
  [`THIRD_PARTY_NOTICES.md`](../THIRD_PARTY_NOTICES.md). RapidOCR tidak
  disertakan. Proyek ini tidak berafiliasi dengan Kuro Games.
- Bundle rilis dibangun di Debian 12 (glibc 2.36, CPython 3.11) sehingga
  portabel ke distro dengan glibc ≥ 2.36. `MIN_GLIBC` di arsip mencatat glibc
  minimum yang benar-benar dipakai; bila build memakai `--host-fallback`,
  angkanya bisa lebih baru dan README menjelaskannya. Arsitektur mengikuti
  build (x86_64). Bundle Windows (zip onedir `.exe`, dibangun native di
  Windows lewat `scripts/build_bundle.py --windows-zip` /
  `release-windows.yml`) memakai `packaging/README-WINDOWS.txt`; belum diuji
  live di Windows.
- Build rilis sendiri: `python scripts/build_release.py` (default: build bundle
  di container Debian 12 via Podman/Docker, lalu buat `.tar.gz` + `.sha256`).
  Lihat [`docs/SETUP.md`](SETUP.md).
