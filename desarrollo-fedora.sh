#!/usr/bin/env bash
# Desarrollo incremental de leeYa dentro de Zed-i18n; no instala otro Zed.
set -Eeuo pipefail
BASE="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
WORK="${LEEYA_FEDORA_HOME:-$BASE/compilacion/fedora}"
MODE="${1:-abrir}"
if [[ $# -gt 0 ]]; then shift; fi
case "$MODE" in
  abrir|preparar|comprobar|compilar|motor) ;;
  ayuda|-h|--help)
    printf '%s\n' 'bash desarrollo-fedora.sh [abrir|preparar|comprobar|compilar|motor]' \
      '  abrir       Prepara, compila incrementalmente y abre la copia de desarrollo (por defecto).' \
      '  preparar    Instala solo dependencias que falten y aplica el parche.' \
      '  comprobar   Valida tipos Rust sin enlazar el ejecutable.' \
      '  compilar    Construye el ejecutable sin abrirlo.' \
      '  motor       Actualiza solamente el motor de voz (sin Rust).' \
      'LEEYA_FEDORA_HOME permite elegir otro disco; LEEYA_JOBS limita el paralelismo.'
    exit 0 ;;
  *) echo "Modo desconocido: $MODE" >&2; exit 2 ;;
esac
[[ "$(uname -s)" == Linux && -f /etc/fedora-release ]] || { echo 'Ejecuta este script en Fedora.'; exit 1; }
[[ "$(id -u)" != 0 ]] || { echo 'Ejecuta como usuario normal, no con sudo.'; exit 1; }
case "$(uname -m)" in x86_64|aarch64) ARCH="$(uname -m)" ;; *) echo 'Arquitectura no prevista.'; exit 1;; esac
export PATH="$HOME/.cargo/bin:$HOME/.local/bin:$PATH"
mkdir -p "$WORK"
WORK="$(cd "$WORK" && pwd)"
ZED="$WORK/zed-i18n/.cache/zed/v1.33.0"
PATCH="$BASE/leeYa-1.33.0.patch"
APPLIED="$WORK/parche-aplicado.patch"
MARKER="$ZED/.leeya-native-prepared"
export CARGO_TARGET_DIR="$WORK/target"
export CARGO_BUILD_JOBS="${LEEYA_JOBS:-2}"
export CARGO_PROFILE_DEV_DEBUG=0
export CARGO_PROFILE_DEV_BUILD_OVERRIDE_DEBUG=0
export CARGO_INCREMENTAL=1
export ZED_I18N_RELEASE_TAG="v1.33.0-i18n.1"
export ZED_UPDATE_EXPLANATION="Actualiza la copia de desarrollo de leeYa desde su repositorio."
trap 'echo "Error en línea $LINENO. Registros: $WORK/*.log. Puedes repetir el comando; se conserva la caché." >&2' ERR

audio_deps() {
  local -a deps=(python3)
  command -v mpv >/dev/null || deps+=(mpv)
  if ! command -v ffmpeg >/dev/null && ! command -v ffprobe >/dev/null; then
    deps+=(ffmpeg-free)
  elif ! command -v ffmpeg >/dev/null || ! command -v ffprobe >/dev/null; then
    echo 'Falta ffmpeg o ffprobe; conserva tu instalación existente y completa la herramienta faltante.' >&2
    return 1
  fi
  install_missing "${deps[@]}"
}
install_missing() {
  local pkg
  local -a missing=()
  for pkg in "$@"; do
    rpm -q "$pkg" >/dev/null 2>&1 || missing+=("$pkg")
  done
  if (( ${#missing[@]} )); then
    echo "Dependencias que faltan: ${missing[*]}"
    sudo dnf install -y "${missing[@]}"
  fi
}
install_motor() {
  audio_deps
  bash "$BASE/instalar.sh" motor "$@"
}
if [[ "$MODE" == motor ]]; then
  install_motor "$@"
  exit
fi

printf '\n1/3 · Dependencias de desarrollo (solo las que falten)\n'
df -h "$WORK"
# Lista Fedora de script/linux de Zed, más herramientas de localización.
install_missing git curl uv gcc gcc-c++ clang lld cmake make pkgconf-pkg-config \
  alsa-lib-devel fontconfig-devel glib2-devel libva-devel wayland-devel \
  libxcb-devel libxkbcommon-x11-devel libX11-devel openssl-devel libzstd-devel \
  vulkan-loader sqlite-devel pipewire xdg-desktop-portal jq tar \
  perl-FindBin perl-IPC-Cmd perl-File-Compare perl-File-Copy
if ! command -v rustup >/dev/null; then
  rust_installer="$(mktemp)"
  curl --proto '=https' --tlsv1.2 -fsSL https://sh.rustup.rs -o "$rust_installer"
  sh "$rust_installer" -y --profile minimal --default-toolchain none
  rm -f -- "$rust_installer"
fi
command -v cargo >/dev/null || { echo 'Rustup no dejó Cargo en PATH.'; exit 1; }

printf '\n2/3 · Preparación del código fuente localizado\n'
digest="$(sha256sum "$PATCH" | cut -d ' ' -f 1)"
if [[ ! -f "$MARKER" ]]; then
  LEEYA_BUILD_HOME="$WORK" bash "$BASE/compilar.sh" preparar "$ARCH"
  cp -- "$PATCH" "$APPLIED"
elif [[ "$(cat "$MARKER")" != "$digest" ]]; then
  # Actualizar solo el parche de leeYa, sin borrar el código ni la caché.
  [[ -f "$APPLIED" ]] && [[ "$(sha256sum "$APPLIED" | cut -d ' ' -f 1)" == "$(cat "$MARKER")" ]] || {
    echo "No se reconoce el parche anterior en $ZED. No se sobrescriben cambios locales." >&2
    exit 1
  }
  git -C "$ZED" apply --check --reverse "$APPLIED"
  git -C "$ZED" apply --reverse "$APPLIED"
  if ! git -C "$ZED" apply --check "$PATCH" || ! git -C "$ZED" apply "$PATCH"; then
    git -C "$ZED" apply "$APPLIED"
    echo 'El nuevo parche no se puede aplicar. Se restauró el anterior.' >&2
    exit 1
  fi
  cp -- "$PATCH" "$APPLIED"
  printf '%s\n' "$digest" > "$MARKER"
else
  echo 'Parche ya aplicado; se reutilizan fuentes y caché.'
  [[ -f "$APPLIED" ]] || cp -- "$PATCH" "$APPLIED"
fi
[[ "$MODE" != preparar ]] || { echo "Fuentes: $ZED"; exit 0; }
cd "$ZED"

printf '\n3/3 · Desarrollo incremental (sin DMG ni instalación global)\n'
if [[ "$MODE" == comprobar ]]; then
  cargo check -p zed --bin zed 2>&1 | tee "$WORK/comprobar.log"
  exit 0
fi
cargo build -p zed --bin zed 2>&1 | tee "$WORK/compilar.log"
[[ -x "$CARGO_TARGET_DIR/debug/zed" ]] || { echo 'No se encontró el ejecutable.'; exit 1; }
echo "Ejecutable: $CARGO_TARGET_DIR/debug/zed"
[[ "$MODE" != compilar ]] || exit 0
if [[ ! -x "$HOME/.leeya-native/bin/leeya" ]] || ! cmp -s "$BASE/runtime/control.py" "$HOME/.leeya-native/runtime/control.py" || ! cmp -s "$BASE/runtime/engine.py" "$HOME/.leeya-native/runtime/engine.py" || ! cmp -s "$BASE/runtime/markup.py" "$HOME/.leeya-native/runtime/markup.py"; then
  install_motor
fi
mkdir -p "$WORK/zed-test"
exec "$CARGO_TARGET_DIR/debug/zed" --user-data-dir "$WORK/zed-test" "$@"
