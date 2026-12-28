# Third-party notices

Astral Atlas's original source code is licensed under the MIT License (see
`LICENSE`). The following third-party components keep their own licenses and
are **not** covered by the MIT license. Official release archives are built
from a clean checkout by fetching these components from their public upstream
sources at build time; none of them are committed to this repository.

## OCR model: IMAO coordinate-ctc

- File: `coord_ctc_v1.onnx` (bundled in release archives under
  `_internal/assets/models/`, fetched locally by `scripts/fetch_ctc_model.py`)
- Upstream: <https://github.com/kahvia-d/IMAO/tree/main/Assets/models/coordinate-ctc>
- License: **GPL-3.0** (GNU General Public License, version 3)
- Upstream source is available at the link above. The model is redistributed
  unmodified in the Linux and Windows release bundles; anyone redistributing
  those bundles must comply with GPL-3.0 for the model and provide the
  corresponding source.

RapidOCR (`rapidocr-onnxruntime`, Apache-2.0) is an optional fallback and is
**not** included in the release bundles.

## Wuthering Waves map assets

- Map tiles, marker lists and marker icons (bundled in release archives under
  `_internal/web/dist/`, fetched locally by `scripts/import_kuro_assets.py` and
  `scripts/update_appsample_assets.py`)
- Copyright **Kuro Games**. All rights remain with Kuro Games.
- These assets are not committed to this repository and no license to them is
  granted by this project. They are included in builds for non-commercial,
  personal use by fans and are fetched from community-maintained public
  sources (appsSample, IMAO, Kuro asset endpoints). Community data may itself
  contain game-derived material; check the upstream terms before redistributing
  or using commercially.

Astral Atlas is an unofficial fan project, **not affiliated with or endorsed by
Kuro Games**. If you are a rights holder and want an asset or release taken
down, open an issue in the repository.

## Bundled Python and JavaScript dependencies

Release archives include third-party Python packages via PyInstaller (OpenCV,
ONNX Runtime, NumPy, websockets, pywebview, mss, Pillow, etc.) and web
dependencies via Vite (React, Leaflet, fonts). Their respective licenses
(MIT, BSD, Apache-2.0, PSF, SIL OFL-1.1, etc.) continue to apply. The full
component/license table is in `docs/ASSETS.md` (shipped as `ASSETS.md` in
release archives).
