# Changelog

Format mengikuti [Keep a Changelog](https://keepachangelog.com/id/1.1.0/) dan
versi mengikuti [Semantic Versioning](https://semver.org/lang/id/).

## [0.8.0] — 2026-12-28

Rilis publik pertama Astral Atlas (`astral-atlas-0.8.0-linux-x86_64.tar.gz`).

### Ditambahkan
- **Sinkronisasi marker *found* dua arah** antara jendela peta utama dan overlay
  mini-map lewat desktop shell: disimpan atomik di
  `~/.local/share/astral-atlas/collected.json`, dilayani `/api/collected/*`,
  dan disiarkan via SSE `collected-changed`. Browser/dev tetap memakai
  `localStorage` + event `storage`.
- **Tampilan marker *found* jelas** di kedua peta: ikon asli diredupkan dengan
  badge centang mint, daftar marker menampilkan centang + coret, dan hit-test
  mini-map memakai seluruh sprite.
- **Overlay mini-map mengikuti pemain** lintas chart (Huanglong, Rinascita,
  Mengzhou, Septimont, Beohr, dll.) dengan ikon asli per tipe yang mengecil saat
  zoom out (22 → ~15 → 8 px), batas 160 marker terdekat, drag untuk pan, strip
  tepi untuk memindahkan, grip sudut untuk resize, dan click-through.
- **Aksi launcher Linux** *Open Mini-map Overlay* yang menjalankan aplikasi
  dengan `--overlay`; `astral-atlas --overlay` tetap tersedia dari terminal.
- **Simulator tracker offline** `scripts/simulate_tracker.py` untuk menguji
  perpindahan chart dan overlay tanpa menjalankan game.
- `CHANGELOG.md`, `THIRD_PARTY_NOTICES.md`, dan `ASSETS.md` ikut disertakan di
  arsip rilis Linux.

### Diperbaiki
- Menutup jendela utama ikut menutup overlay mini-map dan keluar bersih (tanpa
  meninggalkan proses helper).
- Overlay di Hyprland otomatis di-float, di-resize, dipindah, dan di-pin ke
  monitor game; geometri overlay memakai jalur Wayland-safe.
- Perpindahan chart tidak lagi memicu error konteks Leaflet (satu renderer
  kanvas per chart).
- Bundle Linux tidak lagi membocorkan `LD_LIBRARY_PATH` ke proses sistem
  (`hyprctl`, `grim`, `xdg-open`, system Python) lewat `tracker.paths.system_env()`.

### Keamanan & batasan
- Tracking hanya memakai screen capture pasif + OCR; tidak ada pembacaan memori
  proses game, injeksi DLL, input automation, atau hook game.
- Uji live Windows, X11 desktop nyata, GNOME/KDE Wayland, multi-monitor fisik,
  dan DPI 125–150% masih tertunda; lihat `docs/PORTABILITY.md`.
- Model CTC GPL-3.0 dan aset game Kuro Games adalah komponen pihak ketiga; lihat
  `THIRD_PARTY_NOTICES.md` dan `docs/ASSETS.md`.

## [0.7.0] — sebelumnya

- Phase 0–7: capture pasif + CV, OCR koordinat CTC, 15 chart + marker appsample,
  aplikasi desktop native, launcher Linux, bundle onedir, overlay mini-map,
  hotkey global cross-platform, alur update aset, dan distribusi Linux awal.
