# Product Requirements Document (PRD): WuWa Live Interactive Map

> **Versi:** 0.3 (Phase 0–4 terimplementasi)
> **Status:** Phase 0–4 selesai pada mesin dev (Hyprland, `grim`, 1920×1080). Berikutnya Phase 5: uji live di game dan tuning.
> Poin bertanda **[ASUMSI]** masih perlu divalidasi pada dataset, resolusi, dan platform lain.
>
> **Hasil Phase 0 (aset nyata 1920×1080, skala 1.640):** masked `TM_CCOEFF_NORMED` menemukan karakter di `(1024, 750)` dengan skor `0.640` (global 32 ms, lokal 26 ms). ORB global search **ditolak**: estimasi center meleset ke `(~462, 1084)` / `(~292, 954)`. Keputusan ini menjadi dasar FR-5.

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
- Karena mesin dev memakai Hyprland, backend **wlroots (`grim`)** dikerjakan dan diuji lebih dulu di Phase 2. Backend **portal (PipeWire window capture)** juga sudah diimplementasikan dan diuji untuk Hyprland, sehingga tracker tetap membaca window game saat pengguna pindah workspace. Backend lain memakai antarmuka yang sama dan diuji belakangan.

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
| **Baseline terukur (1 frame)** | Error `0 px` pada `(1024,750)`, skor `0.640`, global `31.8 ms`, lokal `25.5 ms` (aset Phase 0) |
| **Lock rate** **[ASUMSI]** | `> 95%` frame berjalan normal berstatus `LOCKED` dengan posisi benar |
| **False-lock rate** **[ASUMSI]** | `< 1%` frame menampilkan posisi salah dengan status `LOCKED` |

**Cara pengukuran:** metrik akurasi dihitung secara offline dengan menjalankan engine pada dataset Phase 0 dan membandingkannya dengan titik *ground truth* manual. Angka target di atas adalah titik awal dan **wajib disesuaikan** setelah melihat hasil nyata.

---

## 7. Roadmap Bertahap

- **Phase 0 (Data Collection & Feasibility):** ✅ selesai. Aset nyata 1920×1080, ROI `(32,23,200,200)`, skala `1.640`; masked template matching lolos gate (skor `0.640`), ORB ditolak.
- **Phase 1 (Foundation):** ✅ selesai. Struktur repo, asset pipeline lokal, `generate_tiles.py`, test peta referensi.
- **Phase 2 (Capture & Calibration):** ✅ selesai untuk `grim` + `mss` + portal window capture (Hyprland/PipeWire); `bettercam` best-effort; kalibrasi ROI + skala manual/dua titik.
- **Phase 3 (CV Engine & Offline Tests):** ✅ selesai. Matcher dua tahap, donut mask, state machine, 66 test, regression aset nyata.
- **Phase 4 (WebSocket + Web Map MVP):** ✅ selesai. Bridge `~5 Hz`, runner capture→CV→WS, UI Leaflet `CRS.Simple` dengan live pin, auto-follow, marker layer/filter/collected.
- **Phase 5 (Live Tuning & Polish):** berikutnya. Uji langsung di game, validasi multi-frame/teleport, frame-diff skip, indikator frame stale untuk window capture, tuning threshold, profil CPU, uji Windows/X11.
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
