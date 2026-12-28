#!/usr/bin/env bash
# Install (or remove) the Astral Atlas Linux bundle for the current user.
#
# Run this script from the extracted release archive (next to AstralAtlas/ and
# icons/). No root, Python, Node or repository checkout is needed at install
# time: the bundle embeds its own Python runtime.
set -euo pipefail

SCRIPT_DIR="$(cd -- "$(dirname -- "${BASH_SOURCE[0]}")" && pwd)"

: "${HOME:?HOME belum diset}"
XDG_DATA_HOME="${XDG_DATA_HOME:-$HOME/.local/share}"

if [ -z "${ASTRAL_ATLAS_PREFIX:-}" ] && [ -f "$SCRIPT_DIR/.astral-atlas-install" ]; then
  # Running the copy installed inside a prefix: uninstall that same prefix.
  PREFIX="$SCRIPT_DIR"
else
  PREFIX="${ASTRAL_ATLAS_PREFIX:-$HOME/.local/opt/astral-atlas}"
fi
BIN_DIR="${ASTRAL_ATLAS_BIN_DIR:-$HOME/.local/bin}"
APPS_DIR="${ASTRAL_ATLAS_APPS_DIR:-$XDG_DATA_HOME/applications}"
ICONS_DIR="${ASTRAL_ATLAS_ICONS_DIR:-$XDG_DATA_HOME/icons}"
BUNDLE_SRC="${ASTRAL_ATLAS_BUNDLE_DIR:-$SCRIPT_DIR/AstralAtlas}"
ICONS_SRC="$SCRIPT_DIR/icons"

UNINSTALL=0
PURGE=0
DRY_RUN=0
NO_DESKTOP=0
NO_BIN=0

STAGING=""
TMP_DESKTOP=""

usage() {
  cat <<'EOF'
Astral Atlas — installer bundle Linux (tanpa root)

Pemakaian:
  ./install.sh [opsi]
  ./install.sh --uninstall [--purge]

Opsi:
  --prefix DIR           folder aplikasi (default: ~/.local/opt/astral-atlas)
  --bin-dir DIR          folder wrapper perintah `astral-atlas` (default: ~/.local/bin)
  --applications-dir DIR folder .desktop (default: ~/.local/share/applications)
  --icons-dir DIR        root tema ikon hicolor (default: ~/.local/share/icons)
  --no-desktop           jangan pasang entri menu/ikon
  --no-bin               jangan pasang wrapper di PATH
  --uninstall            hapus aplikasi, wrapper, launcher, dan ikon
  --purge                dengan --uninstall: hapus juga data pengguna
  --dry-run              tampilkan rencana tanpa menulis apa pun
  --version              tampilkan versi paket
  -h, --help             tampilkan bantuan ini

Contoh:
  ./install.sh
  ./install.sh --prefix "$HOME/.local/opt/astral-atlas"
  ~/.local/opt/astral-atlas/install.sh --uninstall
  ~/.local/opt/astral-atlas/install.sh --uninstall --purge

Data pengguna (tanda marker, peta aktif, localStorage) disimpan di
~/.local/share/astral-atlas dan TIDAK dihapus saat upgrade/uninstall biasa.
EOF
}

say() { printf '%s\n' "$*"; }
die() { printf 'error: %s\n' "$*" >&2; exit 1; }

cleanup() {
  if [ -n "$STAGING" ] && [ -d "$STAGING" ]; then
    rm -rf -- "$STAGING"
  fi
  if [ -n "$TMP_DESKTOP" ] && [ -e "$TMP_DESKTOP" ]; then
    rm -f -- "$TMP_DESKTOP"
  fi
}
trap cleanup EXIT

require_value() {
  if [ "$#" -lt 2 ] || [ -z "${2:-}" ]; then
    die "$1 membutuhkan nilai"
  fi
}

while [ "$#" -gt 0 ]; do
  case "$1" in
    --prefix) require_value "$1" "${2:-}"; PREFIX="$2"; shift 2 ;;
    --prefix=*) PREFIX="${1#*=}"; shift ;;
    --bin-dir) require_value "$1" "${2:-}"; BIN_DIR="$2"; shift 2 ;;
    --bin-dir=*) BIN_DIR="${1#*=}"; shift ;;
    --applications-dir) require_value "$1" "${2:-}"; APPS_DIR="$2"; shift 2 ;;
    --applications-dir=*) APPS_DIR="${1#*=}"; shift ;;
    --icons-dir) require_value "$1" "${2:-}"; ICONS_DIR="$2"; shift 2 ;;
    --icons-dir=*) ICONS_DIR="${1#*=}"; shift ;;
    --uninstall) UNINSTALL=1; shift ;;
    --purge) PURGE=1; shift ;;
    --dry-run) DRY_RUN=1; shift ;;
    --no-desktop) NO_DESKTOP=1; shift ;;
    --no-bin) NO_BIN=1; shift ;;
    --version) UNINSTALL=0; VERSION_ONLY=1; shift ;;
    -h|--help) usage; exit 0 ;;
    *) die "opsi tidak dikenal: $1 (lihat --help)" ;;
  esac
done

abspath() {
  case "$1" in
    /*) printf '%s\n' "$1" ;;
    *) printf '%s/%s\n' "$PWD" "$1" ;;
  esac
}

strip_slashes() {
  local value="$1"
  while [ "${#value}" -gt 1 ] && [ "${value%/}" != "$value" ]; do
    value="${value%/}"
  done
  printf '%s\n' "$value"
}

reject_newlines() {
  case "$1" in
    *$'\n'*|*$'\r'*) die "path tidak boleh mengandung baris baru" ;;
  esac
}

PREFIX="$(strip_slashes "$(abspath "$PREFIX")")"
BIN_DIR="$(strip_slashes "$(abspath "$BIN_DIR")")"
APPS_DIR="$(strip_slashes "$(abspath "$APPS_DIR")")"
ICONS_DIR="$(strip_slashes "$(abspath "$ICONS_DIR")")"
XDG_DATA_HOME="$(strip_slashes "$(abspath "$XDG_DATA_HOME")")"
DATA_DIR="$XDG_DATA_HOME/astral-atlas"
BUNDLE_SRC="$(strip_slashes "$(abspath "$BUNDLE_SRC")")"
ICONS_SRC="$(strip_slashes "$(abspath "$ICONS_SRC")")"
for value in "$PREFIX" "$BIN_DIR" "$APPS_DIR" "$ICONS_DIR" "$XDG_DATA_HOME" "$BUNDLE_SRC"; do
  reject_newlines "$value"
done

package_version() {
  if [ -f "$SCRIPT_DIR/VERSION" ]; then
    head -n 1 "$SCRIPT_DIR/VERSION" | tr -d '\r'
  elif [ -f "$PREFIX/VERSION" ]; then
    head -n 1 "$PREFIX/VERSION" | tr -d '\r'
  else
    printf 'unknown\n'
  fi
}

if [ "${VERSION_ONLY:-0}" = 1 ]; then
  say "Astral Atlas $(package_version)"
  exit 0
fi

# Quote one Exec argument per the Desktop Entry specification.
desktop_quote() {
  local s="$1"
  reject_newlines "$s"
  s=${s//\\/\\\\}
  s=${s//\"/\\\"}
  s=${s//\$/\\\$}
  s=${s//\`/\\\`}
  printf '"%s"' "$s"
}

desktop_value() {
  local s="$1"
  reject_newlines "$s"
  s=${s//\\/\\\\}
  s=${s//$'\t'/\\t}
  printf '%s' "$s"
}

shell_double_escape() {
  local s="$1"
  s=${s//\\/\\\\}
  s=${s//\"/\\\"}
  s=${s//\$/\\\$}
  s=${s//\`/\\\`}
  printf '%s' "$s"
}

refresh_caches() {
  if [ "$DRY_RUN" = 1 ]; then
    return 0
  fi
  if [ -d "$APPS_DIR" ] && command -v update-desktop-database >/dev/null 2>&1; then
    update-desktop-database "$APPS_DIR" >/dev/null 2>&1 || true
  fi
  if [ -d "$ICONS_DIR/hicolor" ] && command -v gtk-update-icon-cache >/dev/null 2>&1; then
    gtk-update-icon-cache -f -t "$ICONS_DIR/hicolor" >/dev/null 2>&1 || true
  fi
}

icon_theme_value() {
  local default_icons
  default_icons="$(realpath -m -- "$XDG_DATA_HOME/icons")"
  local resolved
  resolved="$(realpath -m -- "$ICONS_DIR")"
  if [ "$resolved" = "$default_icons" ]; then
    printf 'astral-atlas\n'
  else
    printf '%s\n' "$ICONS_DIR/hicolor/256x256/apps/astral-atlas.png"
  fi
}

install_icons() {
  local source_root="$1"
  [ -d "$source_root/hicolor" ] || die "ikon tidak ditemukan di $source_root/hicolor"
  local count=0
  local source relative target
  while IFS= read -r -d '' source; do
    relative="${source#"$source_root"/}"
    target="$ICONS_DIR/$relative"
    if [ "$DRY_RUN" = 1 ]; then
      say "[dry-run] pasang ikon $target"
    else
      mkdir -p -- "$(dirname -- "$target")"
      cp -f -- "$source" "$target"
    fi
    count=$((count + 1))
  done < <(find "$source_root/hicolor" -type f -print0 | sort -z)
  [ "$count" -gt 0 ] || die "tidak ada file ikon di $source_root/hicolor"
}

write_desktop_entry() {
  local target="$APPS_DIR/astral-atlas.desktop"
  local icon_value
  icon_value="$(icon_theme_value)"
  TMP_DESKTOP="$(mktemp "${TMPDIR:-/tmp}/astral-atlas-desktop.XXXXXX.desktop")"
  {
    printf '[Desktop Entry]\n'
    printf 'Type=Application\n'
    printf 'Version=1.0\n'
    printf 'Name=Astral Atlas\n'
    printf 'GenericName=Wuthering Waves Live Map\n'
    printf 'Comment=Live interactive map for Wuthering Waves with passive screen-capture tracking\n'
    printf 'Exec=%s\n' "$(desktop_quote "$PREFIX/AstralAtlas")"
    printf 'Path=%s\n' "$(desktop_value "$HOME")"
    printf 'Icon=%s\n' "$(desktop_value "$icon_value")"
    printf 'Terminal=false\n'
    printf 'Categories=Game;\n'
    printf 'Keywords=wuwa;wuthering;waves;map;tracker;atlas;\n'
    printf 'StartupNotify=true\n'
    printf 'StartupWMClass=AstralAtlas\n'
    printf 'Actions=overlay;\n'
    printf '\n[Desktop Action overlay]\n'
    printf 'Name=Open Mini-map Overlay\n'
    printf 'Exec=%s --overlay\n' "$(desktop_quote "$PREFIX/AstralAtlas")"
  } > "$TMP_DESKTOP"

  if command -v desktop-file-validate >/dev/null 2>&1; then
    if ! desktop-file-validate "$TMP_DESKTOP" >/dev/null 2>&1; then
      desktop-file-validate "$TMP_DESKTOP" >&2 || true
      die "desktop-file-validate menolak entri launcher"
    fi
  fi
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] tulis $target"
    return 0
  fi
  mkdir -p -- "$APPS_DIR"
  install -m 0644 -- "$TMP_DESKTOP" "$target"
}

write_wrapper() {
  local target="$BIN_DIR/astral-atlas"
  if [ "$DRY_RUN" = 1 ]; then
    say "[dry-run] tulis wrapper $target"
    return 0
  fi
  mkdir -p -- "$BIN_DIR"
  local temp
  temp="$(mktemp "$BIN_DIR/.astral-atlas.XXXXXX")"
  {
    printf '#!/bin/sh\n'
    printf '# managed by astral-atlas install.sh\n'
    printf 'exec "%s" "$@"\n' "$(shell_double_escape "$PREFIX/AstralAtlas")"
  } > "$temp"
  chmod 0755 -- "$temp"
  mv -f -- "$temp" "$target"
}

uninstall_all() {
  case "$PREFIX" in
    /|"$HOME"|"$HOME/.local"|"$HOME/.local/share"|"$HOME/.local/opt"|"")
      die "prefix tidak aman untuk dihapus: $PREFIX" ;;
  esac
  if [ -e "$PREFIX" ]; then
    if [ -f "$PREFIX/.astral-atlas-install" ]; then
      if [ "$DRY_RUN" = 1 ]; then
        say "[dry-run] hapus folder aplikasi $PREFIX"
      else
        rm -rf -- "$PREFIX"
      fi
    elif [ -d "$PREFIX" ] && [ -z "$(ls -A -- "$PREFIX" 2>/dev/null || true)" ]; then
      if [ "$DRY_RUN" = 1 ]; then
        say "[dry-run] hapus folder kosong $PREFIX"
      else
        rmdir -- "$PREFIX"
      fi
    else
      die "$PREFIX bukan instalasi Astral Atlas (penanda .astral-atlas-install tidak ada)"
    fi
  fi

  local wrapper="$BIN_DIR/astral-atlas"
  if [ -f "$wrapper" ]; then
    if grep -q "managed by astral-atlas install.sh" "$wrapper" 2>/dev/null; then
      if [ "$DRY_RUN" = 1 ]; then
        say "[dry-run] hapus wrapper $wrapper"
      else
        rm -f -- "$wrapper"
      fi
    else
      say "lewati $wrapper (bukan wrapper yang dikelola installer ini)"
    fi
  fi

  local desktop="$APPS_DIR/astral-atlas.desktop"
  if [ -f "$desktop" ]; then
    if [ "$DRY_RUN" = 1 ]; then
      say "[dry-run] hapus launcher $desktop"
    else
      rm -f -- "$desktop"
    fi
  fi

  local icon
  shopt -s nullglob
  for icon in "$ICONS_DIR"/hicolor/*/apps/astral-atlas.*; do
    if [ "$DRY_RUN" = 1 ]; then
      say "[dry-run] hapus ikon $icon"
    else
      rm -f -- "$icon"
    fi
  done
  shopt -u nullglob

  if [ "$PURGE" = 1 ] && [ -e "$DATA_DIR" ]; then
    if [ "$DRY_RUN" = 1 ]; then
      say "[dry-run] hapus data pengguna $DATA_DIR"
    else
      rm -rf -- "$DATA_DIR"
    fi
  fi

  refresh_caches
  if [ "$PURGE" = 1 ]; then
    say "Astral Atlas dihapus (termasuk data pengguna di $DATA_DIR)."
  else
    say "Astral Atlas dihapus."
    if [ -e "$DATA_DIR" ]; then
      say "Data pengguna dipertahankan di $DATA_DIR (pakai --purge untuk menghapusnya)."
    fi
  fi
}

if [ "$UNINSTALL" = 1 ]; then
  uninstall_all
  exit 0
fi

VERSION="$(package_version)"

case "$PREFIX" in
  /|"$HOME"|"$HOME/.local"|"$HOME/.local/share"|"$HOME/.local/opt"|"")
    die "prefix tidak aman: $PREFIX" ;;
esac

[ -f "$BUNDLE_SRC/AstralAtlas" ] || die "bundle AstralAtlas tidak ditemukan di $BUNDLE_SRC (jalankan dari folder hasil ekstrak arsip)"
[ -d "$BUNDLE_SRC/_internal" ] || die "_internal bundle tidak ditemukan di $BUNDLE_SRC"
[ -x "$BUNDLE_SRC/AstralAtlas" ] || die "executable $BUNDLE_SRC/AstralAtlas tidak executable"

if [ "$NO_DESKTOP" = 0 ]; then
  [ -d "$ICONS_SRC/hicolor" ] || die "ikon tidak ditemukan di $ICONS_SRC/hicolor"
fi

if [ -e "$PREFIX" ] && [ -n "$(ls -A -- "$PREFIX" 2>/dev/null || true)" ] \
   && [ ! -f "$PREFIX/.astral-atlas-install" ]; then
  die "$PREFIX sudah ada dan bukan instalasi Astral Atlas; pilih --prefix lain"
fi

if [ "$DRY_RUN" = 1 ]; then
  say "[dry-run] pasang Astral Atlas $VERSION ke $PREFIX"
  say "[dry-run]   bundle: $BUNDLE_SRC"
  if [ "$NO_BIN" = 0 ]; then
    write_wrapper
  fi
  if [ "$NO_DESKTOP" = 0 ]; then
    install_icons "$ICONS_SRC"
    write_desktop_entry
  fi
  say "[dry-run] selesai (tidak ada file diubah)"
  exit 0
fi

mkdir -p -- "$(dirname -- "$PREFIX")"
STAGING="$(mktemp -d "$(dirname -- "$PREFIX")/.astral-atlas.XXXXXX")"
cp -a -- "$BUNDLE_SRC/." "$STAGING/"
if [ -f "$SCRIPT_DIR/install.sh" ]; then
  cp -f -- "$SCRIPT_DIR/install.sh" "$STAGING/install.sh"
  chmod 0755 -- "$STAGING/install.sh"
fi
printf '%s\n' "$VERSION" > "$STAGING/VERSION"
printf 'installed-by=astral-atlas-install\n' > "$STAGING/.astral-atlas-install"
if [ -e "$PREFIX" ]; then
  rm -rf -- "$PREFIX"
fi
mv -- "$STAGING" "$PREFIX"
STAGING=""

if [ "$NO_BIN" = 0 ]; then
  write_wrapper
fi
if [ "$NO_DESKTOP" = 0 ]; then
  install_icons "$ICONS_SRC"
  write_desktop_entry
fi
refresh_caches

say "Astral Atlas $VERSION terpasang."
say "  aplikasi : $PREFIX/AstralAtlas"
if [ "$NO_BIN" = 0 ]; then
  say "  perintah : $BIN_DIR/astral-atlas"
fi
if [ "$NO_DESKTOP" = 0 ]; then
  say "  launcher : $APPS_DIR/astral-atlas.desktop"
fi
say "  data     : $DATA_DIR (dipertahankan saat upgrade/uninstall)"
if [ "$NO_BIN" = 0 ]; then
  case ":$PATH:" in
    *":$BIN_DIR:"*) ;;
    *) say "catatan  : tambahkan $BIN_DIR ke PATH agar perintah 'astral-atlas' bisa dipanggil dari terminal" ;;
  esac
fi
say ""
say "Jalankan 'astral-atlas --doctor' untuk memeriksa dependensi sistem,"
say "lalu buka Astral Atlas dari menu aplikasi/rofi."
say "Uninstall: $PREFIX/install.sh --uninstall"
