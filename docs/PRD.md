# Product Requirements Document (PRD): WuWa Live Interactive Map

> **Versi:** 0.2 (revisi setelah sesi discovery)
> **Status:** Draft, menunggu validasi data nyata di Phase 0
> Poin bertanda **[ASUMSI]** adalah usulan yang belum divalidasi dan harus dikonfirmasi atau direvisi setelah Phase 0.

---

## 1. Ringkasan Produk
**WuWa Live Interactive Map** adalah aplikasi peta interaktif untuk *Wuthering Waves* yang menampilkan **posisi karakter secara real-time** menggunakan metode **Passive Screen Capture + Computer Vision (CV)**.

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
   - Map UI berbasis web (React + Leaflet) sehingga bisa dibuka di browser, monitor kedua, maupun perangkat lain di jaringan lokal.
4. **Evidence-Driven:**
   - Keputusan CV (preprocessing, threshold, skala) ditentukan dari data nyata (Phase 0), bukan tebakan.
5. **Legal-Clean Repo:**
   - Repo tidak berisi aset hak cipta Kuro Games (lihat bagian 8).

---

## 3. Non-Goals (Di luar Cakupan MVP)
- **Tidak** membaca koordinat `Z` (ketinggian) dari memori game.
- **Tidak** menggunakan DirectX/Vulkan overlay hook ke dalam proses game.
- **Tidak** menyertakan fitur *auto-route*, *auto-walk*, *auto-collect*, atau *macro*.
- **Tidak** mem-build fitur tambahan sebelum core tracking stabil (misal: *custom route sharing*, *cloud sync*, *hotkey overlay*).
- **Tidak** mendistribusikan gambar peta, ikon, atau dataset marker di dalam repo.
- **Tidak** mendukung minimap mode rotasi (non-Locked North) di MVP.
- **Tidak** mendukung adaptasi resolusi sepenuhnya otomatis di MVP. Pengguna dengan resolusi lain cukup menjalankan kalibrasi ulang (tracker mendeteksi perubahan dan memintanya).

---

## 4. Target Pengguna & Lingkungan

| Komponen | Spesifikasi Target |
| :--- | :--- |
| **OS (referensi dev)** | Linux, sesi **Hyprland (Wayland, wlroots)** |
| **OS (didukung)** | Linux (X11 & Wayland: wlroots / GNOME / KDE) dan Windows 10/11 |
| **Resolusi referensi** | **1920×1080, scale 1** (ukuran minimap bawaan game) |
| **Mode Game** | Borderless Windowed |
| **Setting Minimap** | Locked North (Utara tetap di atas) |
| **Tampilan Map** | Browser modern (monitor kedua / HP via LAN) |
| **Cakupan peta MVP** | 1 region uji (mis. Jinzhou/Huanglong) |

**Prinsip: mesin dev hanya referensi pengujian, bukan batasan produk.** Aplikasi ditujukan untuk pengguna umum di Windows dan Linux. Konsekuensinya:
- Tidak ada path, compositor, atau resolusi yang di-hardcode. Semua bergantung pada config dan kalibrasi.
- Setiap backend capture berada di balik antarmuka yang sama, dan dipilih otomatis (dengan opsi override) berdasarkan OS/session.
- Karena mesin dev memakai Hyprland, backend **wlroots (`grim`)** dikerjakan dan diuji lebih dulu di Phase 2. Backend lain tetap dibangun dengan antarmuka yang sama dan diuji belakangan.

**Matriks dukungan (target rilis MVP):**

| Platform | Backend capture | Status target MVP |
| :--- | :--- | :--- |
| Linux Wayland (wlroots: Hyprland, Sway) | `grim` | Diuji penuh (mesin dev) |
| Linux X11 | `mss` / `fastgrab` | Diuji (perlu mesin/VM) |
| Linux GNOME/KDE Wayland | PipeWire / `xdg-desktop-portal` | Best-effort, diuji bila ada penguji |
| Windows 10/11 | `bettercam` (DXGI), fallback `mss` | Diuji (perlu mesin/penguji Windows) |

**Resolusi:** akurasi divalidasi di 1920×1080 lebih dulu. Resolusi lain (1440p, 4K, dll.) didukung lewat kalibrasi ulang, dan tidak dijamin akurat sampai dites.

---

## 5. Kebutuhan Fungsional (MVP)

### 5.1. Passive Screen Capture & Kalibrasi (`tracker/capture/`)
- **FR-1:** Mengambil gambar area ROI minimap secara pasif di:
  - Linux X11 (`mss` / `fastgrab`)
  - Linux Wayland wlroots (`grim` pipe memori) dan GNOME/KDE (`PipeWire` / `xdg-desktop-portal`)
  - Windows (`bettercam` DXGI dengan fallback `mss`)
- **FR-2:** Tool kalibrasi satu kali (`calibrate_roi.py`) untuk menentukan posisi dan ukuran minimap. Hasil disimpan sebagai rasio relatif terhadap resolusi layar.
- **FR-2a (Binding kalibrasi):** Hasil kalibrasi (ROI, `scale_ratio`) disimpan **bersama resolusi layar dan ukuran ROI saat kalibrasi**. Jika resolusi atau ukuran ROI berubah saat runtime, tracker menolak jalan dan meminta kalibrasi ulang (tidak diam-diam memakai skala yang salah).

### 5.2. Computer Vision Position Engine (`tracker/cv/`)
- **FR-3 (UI Masking):** Mengabaikan bagian tengah minimap (ikon panah karakter) dan bingkai luar kompas agar pencocokan fokus pada kontur terrain/jalan.
- **FR-3a (Preprocessing Seragam):** Minimap dan peta dunia melewati pipeline preprocessing yang **identik** (grayscale, CLAHE, dan/atau edge/gradient). Kombinasi final dipilih berdasarkan hasil eksperimen Phase 0. Alasan: gaya visual minimap game berbeda dari artwork peta dunia, dan ini risiko utama akurasi.
- **FR-4 (Frame-Diff Skip):** Melewati pemrosesan CV jika piksel minimap tidak berubah signifikan (karakter diam atau di menu).
- **FR-5 (Two-Stage Matching):**
  - *Global Search* (ORB Feature Matching pada peta *downscaled*) saat awal, atau setelah *lost lock* / *teleport*.
  - *Local Tracking* (`cv2.matchTemplate` pada radius terbatas di sekitar posisi terakhir) saat berjalan normal.
- **FR-5a (Hybrid Scale Calibration):**
  - `scale_ratio` (1 px minimap = X px peta dunia) ditentukan **sekali** saat kalibrasi/Global Search, memakai ORB (scale-invariant) atau multi-scale sweep satu kali.
  - Disimpan di `config.json` dengan opsi **override manual**.
  - Saat runtime, minimap di-resize dengan `scale_ratio` tetap sebelum `matchTemplate` (tanpa multi-scale per frame).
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
- **FR-10:** Menampilkan pin posisi karakter live dengan interpolasi halus dan indikator status (`LOCKED`, `SEARCHING`, `PAUSED`, `DISCONNECTED`).
- **FR-11:** Toggle **Auto-Follow** agar kamera peta mengikuti karakter.
- **FR-12:** Layer marker dasar (Teleport/Beacon, Chest, Casket, dll.) dengan filter kategori dan status "Collected" tersimpan di `localStorage`.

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
| **CPU Tracker** | `< 5%` rata-rata pada CPU modern di 5 FPS |
| **Latensi tracking** | `< 250 ms` dari gerakan di layar ke pembaruan posisi di peta |
| **Re-lock setelah teleport** | `< 2 detik` |
| **Kestabilan** | Tidak ada lonjakan pin acak saat menu `Esc`, loading, atau cutscene |
| **Memori peta uji** | 4096×4096 grayscale ≈ 16 MB (berwarna 3 channel ≈ 50 MB); runtime CV memakai grayscale |
| **Akurasi posisi** **[ASUMSI]** | Median error `< 10` px peta, p95 `< 30` px pada dataset Phase 0 |
| **Lock rate** **[ASUMSI]** | `> 95%` frame berjalan normal berstatus `LOCKED` dengan posisi benar |
| **False-lock rate** **[ASUMSI]** | `< 1%` frame menampilkan posisi salah dengan status `LOCKED` |

**Cara pengukuran:** metrik akurasi dihitung secara offline dengan menjalankan engine pada dataset Phase 0 dan membandingkannya dengan titik *ground truth* manual. Angka target di atas adalah titik awal dan **wajib disesuaikan** setelah melihat hasil nyata.

---

## 7. Roadmap Bertahap

- **Phase 0 (Data Collection & Feasibility):**
  - Siapkan peta referensi 1 region (lokal, tidak di-commit) dan ambil data marker.
  - Rekam gameplay 5–10 menit di 1 region pada 1920×1080; ekstrak frame minimap.
  - Tandai manual beberapa posisi *ground truth* (minimap ↔ koordinat peta).
  - Eksperimen preprocessing (grayscale, CLAHE, edge) dan ukur seberapa mirip minimap vs peta.
  - **Gate:** jika pencocokan tidak layak sama sekali, tinjau ulang pendekatan sebelum lanjut ke Phase 3.
  - Output: dataset regression, nilai `scale_ratio` awal, keputusan preprocessing, angka target akurasi final.
- **Phase 1 (Foundation):** Struktur repo, asset pipeline lokal, `generate_tiles.py`, test peta referensi.
- **Phase 2 (Capture & Calibration):** Backend capture (prioritas **wlroots/`grim`**, lalu X11, Windows, GNOME/KDE) + tool kalibrasi ROI dan skala (termasuk fallback 2 titik).
- **Phase 3 (CV Engine & Offline Tests):** Matcher dua tahap + unit test sintetis + regression test memakai dataset Phase 0, dengan laporan akurasi otomatis.
- **Phase 4 (WebSocket + Web Map MVP):** Server WebSocket + UI Leaflet `CRS.Simple` dengan live pin dan marker dasar.
- **Phase 5 (Live Tuning & Polish):** Uji langsung di game, tuning threshold, optimasi performa.
- **Post-MVP:** *Always-on-Top* overlay (Tauri/Electron), deteksi layer gua/underground, quick-mark hotkey, auto-update aset tiap patch, dukungan multi-resolusi/ultrawide, minimap rotasi.

---

## 8. Aset, Lisensi & Legal
- Gambar peta Wuthering Waves adalah hak cipta Kuro Games. **Tidak ada gambar peta, ikon, atau aset turunan game yang di-commit ke repo.**
- Aset diperoleh secara lokal oleh pengguna (stitching sendiri atau asset pack terpisah yang diunduh saat setup).
- Data marker memakai sumber komunitas open-source (mis. `Arikatsu/WutheringWaves_Data` atau JSON publik) lewat script adapter.
- **Action item:** cek lisensi setiap sumber data komunitas sebelum dipakai atau didokumentasikan. Marker, ikon, dan metadata di dalamnya bisa saja turunan aset game.
- Dokumentasi repo menyertakan disclaimer: proyek ini tidak berafiliasi dengan Kuro Games.

---

## 9. Arsitektur Teknis (Draft)

| Aspek | Keputusan awal |
| :--- | :--- |
| **Backend** | Python 3.11+ **[ASUMSI]**, dependensi dikelola lewat `pyproject.toml` (mis. `uv` atau `venv`) |
| **Config** | `config.json` (ROI, resolusi kalibrasi, `scale_ratio`, threshold, port, bind address) dengan skema tervalidasi |
| **Logging** | Logging terstruktur ke stdout/file; mode debug opsional menyimpan frame minimap dan hasil match untuk analisis (**default mati**, karena memakan disk) |
| **Frontend** | React + Leaflet `CRS.Simple`, tile dari `assets/` lokal |
| **Struktur** | `tracker/capture`, `tracker/cv`, `tracker/server.py`, `web/`, `tools/`, `tests/`, `assets/` (git-ignored), `docs/` |

---

## 10. Risiko & Mitigasi

| Risiko | Dampak | Mitigasi |
| :--- | :--- | :--- |
| Gaya visual minimap berbeda dari peta dunia sehingga matching gagal | Tinggi | Phase 0 sebagai gate; preprocessing seragam; edge/gradient; eksperimen sebelum coding penuh |
| Skala salah atau berubah (resolusi/HUD scale) | Tinggi | Binding kalibrasi ke resolusi; wajib kalibrasi ulang; fallback 2 titik |
| Update game mengubah tampilan minimap atau peta | Sedang | Dataset regression; script regenerasi aset; kalibrasi ulang |
| Capture Wayland butuh izin portal atau berbeda per compositor | Sedang | Mulai dari wlroots (`grim`); abstraksi backend; dokumentasi per compositor |
| Area berulang/tekstur mirip menyebabkan false-lock | Sedang | Distance gating; confidence threshold; metrik false-lock di test |
| Lisensi data komunitas tidak jelas | Sedang | Cek lisensi; adapter tanpa menyalin data ke repo |
| Aset peta tidak tersedia/berkualitas rendah | Sedang | Phase 0 memverifikasi sumber peta sebelum investasi lanjut |
| CPU melebihi target | Rendah | Frame-diff skip; matching lokal terbatas; peta downscaled untuk global search |
| Pin melompat saat transisi (menu/loading) | Sedang | State `PAUSED`/`LOST_LOCK`; gating; test dengan rekaman transisi |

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
3. Angka target akurasi final (menunggu hasil Phase 0).
4. Resolusi apa saja yang wajib divalidasi sebelum rilis publik (mis. 1080p, 1440p, 4K, ultrawide)?
5. Siapa yang menguji di Windows dan X11/GNOME/KDE? Tanpa mesin atau penguji, backend tersebut statusnya hanya best-effort.
6. Apakah repo perlu CI (mis. GitHub Actions) yang menjalankan test CV offline di Linux dan Windows untuk menjaga kompatibilitas lintas platform?
