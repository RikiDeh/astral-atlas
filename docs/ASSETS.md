# Aset, Update, dan Lisensi

Dokumen ini menjelaskan cara memperbarui aset peta setelah patch game dan
status lisensi setiap komponen. Semua aset pihak ketiga tetap di folder
`assets/` dan `web/public/` yang **git-ignored**; repo hanya berisi skrip dan
dokumentasi.

## 1. Alur update aset setelah patch game

Satu perintah untuk menyegarkan metadata dari sumber publik appsample, lalu
menjalankan pipeline yang sudah ada:

```bash
# 1. Cek dulu tanpa menulis apa pun (butuh internet)
python scripts/update_appsample_assets.py --check

# 2. Tulis metadata ke assets/appsample_cache/
python scripts/update_appsample_assets.py

# 3. Jalankan pipeline berat (decode marker -> tile/chart -> align -> web)
python scripts/update_appsample_assets.py --run

# Bisa juga mulai dari langkah tertentu (1=decode, 2=tile, 3=align, 4=web)
python scripts/update_appsample_assets.py --run --from-step 4
```

Yang diunduh `update_appsample_assets.py` (semua ke `assets/appsample_cache/`):

| File | Sumber | Isi |
| :--- | :--- | :--- |
| `markers_all.v3.json` | `game-data.lemonapi.com/ww/markers_all.v3.json` (mirror `game-data.b-cdn.net`) | bundle marker mentah (encoded) |
| `marker_names.json` | `wuthering-waves-map.appsample.com/api/markerNames.json` + blob nama monster di bundle JS | 133 tipe marker -> nama Inggris |
| `map_configs.json` | bundle Next.js situs (`/_next/static/chunks/pages/_app-*.js`) | URL tile, zoom, `tileBounds` per peta |
| `region_names.json` | blob JSON di bundle `_app` | nama Inggris 15 peta |
| `map_categories.json` | tabel `category:` di bundle `_app` | kategori marker per peta (termasuk `others`/`monster` yang dibangun programatik) |

Langkah pipeline setelahnya (dipanggil otomatis oleh `--run`):

1. `python scripts/import_appsample.py` - decode `markers_all.v3.json` -> `markers.json`
2. `python scripts/fetch_appsample_tiles.py` - unduh tile appsample + stitch `charts/<slug>.png`
3. `python scripts/align_appsample_regions.py` - SIFT chart -> affine HUD
4. `python scripts/build_web_regions.py --all` - tile WebP, marker, `regions.json`, manifest tracker

Prasyarat langkah 3: `assets/maps/` (peta Kuro) sudah ada dari
`scripts/import_kuro_assets.py`; langkah ini butuh beberapa menit dan ratusan MB.

Setelah pipeline selesai:

```bash
cd web && npm run build && cd ..      # segarkan web/dist
python scripts/build_bundle.py        # opsional: bundle Linux onedir
```

Langkah manual lain yang tidak tercakup updater:

- **Model OCR CTC:** `python scripts/fetch_ctc_model.py` (SHA-256 dicek; model 1 MB, GPL-3.0).
- **Ikon marker Kuro:** `python scripts/import_kuro_assets.py --region all` (mengunduh metadata Kuro + `icon-manifest.json` IMAO lalu menyimpan ikon per tipe ke `assets/marker_icons/`).
- **Preview wuthering.gg (opsional, untuk alignment):** `python scripts/fetch_wgg_previews.py` (butuh `wgg_data.json`; `align_appsample_regions.py` tetap jalan tanpa file ini, hanya melewati cek silang wgg).

### Jika situs appsample berubah

Parser di `update_appsample_assets.py` membaca bundle JS dengan regex. Kalau
situs mengganti struktur bundle, `--check` akan gagal dengan pesan jelas
(`cannot parse the map table ...` / `cannot find the site's _app chunk`).
Perbaikannya ada di fungsi `parse_map_configs`, `parse_region_names`,
`parse_map_categories`, dan `parse_monster_names`; tes parser ada di
`tests/test_update_assets.py` dan tidak membutuhkan internet.

## 2. Lisensi & atribusi

Repo ini tidak menyertakan aset game. Tabel berikut merangkum status lisensi
komponen yang dipakai atau diunduh saat setup.

| Komponen | Lisensi / status | Catatan |
| :--- | :--- | :--- |
| Gambar peta, marker, ikon Wuthering Waves | Hak cipta Kuro Games | Tidak di-commit; diunduh saat setup/build ke `assets/`/`web/public/`. Tidak ada lisensi yang diberikan; rilis publik memuatnya untuk pemakaian fan non-komersial. |
| Data marker & chart appsample | Sumber publik appsample (tidak resmi) | Diunduh lokal untuk penggunaan pribadi; cek ulang sebelum redistribusi. |
| Model OCR `coord_ctc_v1.onnx` | GPL-3.0 (IMAO, kahvia-d/IMAO) | Tidak di-commit; diunduh `fetch_ctc_model.py`. Sumber: <https://github.com/kahvia-d/IMAO/tree/main/Assets/models/coordinate-ctc>. Bila didistribusikan dalam bundle, ikuti syarat GPL-3.0 dan sediakan sumbernya. |
| RapidOCR (`rapidocr-onnxruntime`) | Apache-2.0 | Opsional; tidak disertakan di bundle Linux. |
| OpenCV (`opencv-python`) | Apache-2.0 | Termasuk di bundle (dengan Qt/FFmpeg). |
| NumPy | BSD-3-Clause (dan komponen lain) | Termasuk di bundle. |
| ONNX Runtime | MIT | Termasuk di bundle. |
| `mss` | MIT | Termasuk di bundle. |
| `websockets` | BSD-3-Clause | Termasuk di bundle. |
| Pillow | MIT-CMU | Termasuk di bundle. |
| `pywebview` | BSD-3-Clause | Termasuk di bundle. |
| `bottle`, `proxy-tools` | MIT | Dependensi pywebview. |
| PyInstaller | GPL-2.0 dengan pengecualian | Hanya alat build; tidak masuk bundle. |
| Leaflet | BSD-2-Clause | Termasuk di `web/dist`. |
| React / React DOM | MIT | Termasuk di `web/dist`. |
| `@fontsource/chakra-petch`, `@fontsource/cormorant-garamond` | SIL OFL-1.1 | Termasuk di `web/dist`. |
| Vite, TypeScript, plugin React, `@types/*` | MIT / Apache-2.0 | Hanya alat build. |

Catatan penting:

- **Lisensi kode repo:** MIT (lihat `LICENSE`). Model CTC (GPL-3.0) dan aset
  game (hak cipta Kuro Games, pemakaian pribadi) tidak tercakup lisensi MIT
  tersebut dan tetap mengikuti syarat masing-masing seperti tabel di atas.
- **Arsip rilis publik** (`.github/workflows/release-*.yml`) dibangun dari
  checkout bersih: workflow mengambil model CTC, ikon, tile, dan marker dari
  sumber publik saat build lalu mengemasnya. Repo tidak pernah menyimpan aset
  tersebut. Setiap arsip menyertakan `LICENSE`, `ASSETS.md`, dan
  `THIRD_PARTY_NOTICES.md`; syarat GPL-3.0 untuk model CTC dan status aset Kuro
  Games dijelaskan di sana. Pembangun/pendistribusi ulang wajib memeriksa dan
  mematuhi ketentuan pihak ketiga masing-masing.
- Proyek ini tidak berafiliasi dengan Kuro Games. Semua aset game adalah hak
  cipta pemiliknya; bila pemilik hak keberatan, rilis/aset terkait akan ditarik.
- Sebelum menambah sumber data komunitas baru, catat sumber dan lisensinya di
  tabel ini.
