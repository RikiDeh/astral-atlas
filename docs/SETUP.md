# Setup, Kalibrasi & Troubleshooting

Dokumen ini menjelaskan Phase 1 (foundation) dan Phase 2 (capture & kalibrasi) yang sudah tersedia. Semua perintah dijalankan dari root project `wuwa-live-map/`.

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
| Wayland wlroots (Hyprland/Sway) | `grim` | Diuji penuh |
| Linux X11 | `mss` | Diuji lewat unit test; butuh sesi X11 untuk live |
| Windows 10/11 | `bettercam` → fallback `mss` | Implementasi best-effort, belum diuji di Windows |
| GNOME/KDE Wayland | `portal` | Belum diimplementasikan (pesan error jelas) |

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

Contoh hasil di mesin dev (Hyprland, `grim`, ROI 260×260):

```text
backend: grim | screen: 1920x1080
using calibrated ROI x=1590 y=40 w=260 h=260
  frame  1/10: 260x260 in 13.8 ms
summary: avg 16.8 ms | grab-only 59.6 FPS
```

Jika muncul error `calibration was made for 2560x1440...`, jalankan ulang `calibrate_roi.py` pada resolusi sekarang.

---

## 6. Pipeline Aset Peta

Aset **tidak** masuk repo (`assets/` dan `web/public/tiles/` di-ignore). Sediakan gambar peta sendiri.

### Tile Leaflet

```bash
python scripts/generate_tiles.py ~/maps/jinzhou.png -o web/public/tiles --clean
```

Output: `{z}/{x}/{y}.png` (XYZ, baris 0 di atas), edge tile dipadding transparan, dan `web/public/tiles/tiles.json` berisi `width`, `height`, `max_zoom`, `bounds`, dll.

Contoh pemakaian nanti di Leaflet:

```js
const map = L.map("map", { crs: L.CRS.Simple, minZoom: 0 });
L.tileLayer("/tiles/{z}/{x}/{y}.png", {
  tileSize: 256,
  minZoom: 0,
  maxZoom: 3,
  noWrap: true,
  tms: false,
  bounds: [[-1080, 0], [0, 1920]],
}).addTo(map);
```

### Preprocessing untuk CV

```bash
python scripts/prepare_cv_map.py ~/maps/jinzhou.png
```

Menghasilkan di `assets/cv/`:

- `*_gray.png` — grayscale
- `*_clahe.png` — grayscale + CLAHE
- `*_edge.png` — CLAHE + Canny
- `*_gray_global.png`, `*_clahe_global.png` — downscale 0.5× untuk ORB global search

Pipeline ini sama persis dengan yang nanti dipakai untuk crop minimap (PRD FR-3a).

---

## 7. Test & Quality

```bash
.venv/bin/python -m pytest
```

Test mencakup config binding, geometri, kalkulasi skala, registry capture, tile pyramid, dan preprocessing. Test tidak butuh sesi grafis.

---

## 8. Troubleshooting

| Gejala | Penyebab / solusi |
| :--- | :--- |
| `grim failed: -o and -g are mutually exclusive` | Sudah ditangani: region memakai `-g`, full screen memakai `-o`. Update kode jika memakai versi lama. |
| `mss` menghasilkan layar hitam | Sesi Wayland. Gunakan `grim` (wlroots) atau tunggu dukungan portal. |
| `OpenCV GUI is unavailable` | Tidak ada `DISPLAY`/`WAYLAND_DISPLAY`, atau OpenCV tanpa GUI. Pakai `--roi`, `--image`, atau argumen titik CLI. |
| `calibration was made for ...` | Resolusi/scale layar berubah. Jalankan ulang kalibrasi. |
| `scale_ratio is not set` | Jalankan `calibrate_scale.py` atau `calibrate_roi.py --scale-ratio`. |
| `backend 'portal' is not available` | GNOME/KDE Wayland belum didukung. Gunakan sesi X11 atau compositor wlroots. |
| Capture monitor salah di multi-monitor | Berikan `--output NAMA_MONITOR` saat kalibrasi/capture (Hyprland). |
| `config file is not valid JSON` | Perbaiki/hapus `config.json`, lalu kalibrasi ulang. |

Catatan multi-monitor: kalibrasi menganggap ROI relatif terhadap monitor yang dipilih. Backend `grim` menambahkan offset monitor ke koordinat `-g`; backend lain memakai monitor primer.

---

## 9. Langkah Berikutnya

- **Phase 0:** kumpulkan peta referensi, rekaman minimap 1080p, dan ground truth untuk mengukur kelayakan matching.
- **Phase 3:** engine ORB global + `matchTemplate` lokal, stability filter, regression report.
- **Phase 4:** WebSocket bridge + UI Leaflet.
