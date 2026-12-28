#!/usr/bin/env python3
"""Download IMAO's tiny coordinate CTC model used by the live tracker.

The model is 1 MB and reads the bottom-left ``X,Y,Z`` readout in about 1 ms on
CPU. It is **not redistributed** with this repository: it lives upstream under
GPL-3.0 and this script fetches it into the git-ignored ``assets/`` tree.

Examples:
    python scripts/fetch_ctc_model.py
    python scripts/fetch_ctc_model.py --check
    python scripts/fetch_ctc_model.py --force
"""

from __future__ import annotations

import argparse
import hashlib
import sys
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DEFAULT_DEST = ROOT / "assets" / "models" / "coord_ctc_v1.onnx"
MODEL_URL = (
    "https://raw.githubusercontent.com/kahvia-d/IMAO/main/"
    "Assets/models/coordinate-ctc/coord_ctc_v1.onnx"
)
SHA256 = "37c6c1d6a4127c5c4d5ab5a70e2d415ca3f001a2a97e28fdda88786f16aef043"
LICENSE_NOTE = (
    "Model: IMAO coordinate-ctc (GPL-3.0)\n"
    "Source: https://github.com/kahvia-d/IMAO/tree/main/Assets/models/coordinate-ctc\n"
    "Fetched locally only; do not commit it into this repository."
)


def sha256_of(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as handle:
        for chunk in iter(lambda: handle.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--dest", type=Path, default=DEFAULT_DEST)
    parser.add_argument("--force", action="store_true", help="Re-download even if valid")
    parser.add_argument(
        "--check", action="store_true", help="Only verify the local model exists"
    )
    return parser


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    dest = args.dest.expanduser()
    if args.check:
        if dest.is_file() and sha256_of(dest) == SHA256:
            print(f"ok: {dest}")
            return 0
        print(f"missing or outdated: {dest}", file=sys.stderr)
        print("Run: python scripts/fetch_ctc_model.py", file=sys.stderr)
        return 1

    if dest.is_file() and not args.force:
        if sha256_of(dest) == SHA256:
            print(f"already present: {dest}")
            print(LICENSE_NOTE)
            return 0
        print(f"checksum mismatch, re-downloading: {dest}", file=sys.stderr)

    dest.parent.mkdir(parents=True, exist_ok=True)
    tmp = dest.with_suffix(dest.suffix + ".part")
    print(f"downloading {MODEL_URL}")
    last_error: OSError | None = None
    for attempt in range(3):
        try:
            with urllib.request.urlopen(MODEL_URL, timeout=60) as response:
                tmp.write_bytes(response.read())
            last_error = None
            break
        except OSError as exc:
            last_error = exc
            tmp.unlink(missing_ok=True)
            if attempt < 2:
                time.sleep(1.0 * (attempt + 1))
    if last_error is not None:
        print(f"download failed: {last_error}", file=sys.stderr)
        return 1

    actual = sha256_of(tmp)
    if actual != SHA256:
        tmp.unlink(missing_ok=True)
        print(
            f"checksum mismatch: got {actual}, expected {SHA256}",
            file=sys.stderr,
        )
        return 1

    tmp.replace(dest)
    print(f"saved: {dest} ({dest.stat().st_size / 1e6:.1f} MB)")
    print(LICENSE_NOTE)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
