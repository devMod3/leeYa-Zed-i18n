#!/usr/bin/env bash
set -euo pipefail
BASE="$(cd "$(dirname "$0")" && pwd)"
WORK="${LEEYA_BUILD_HOME:-$BASE/compilacion}"
MODE="${1:-compilar}"
ARCH="${2:-x86_64}"
case "$MODE" in preparar|compilar) ;; *) echo 'Uso: bash compilar.sh [preparar|compilar] [x86_64|aarch64]'; exit 2;; esac
case "$ARCH" in x86_64|aarch64) ;; *) exit 2;; esac
for cmd in git uv; do command -v "$cmd" >/dev/null || { echo "Falta $cmd"; exit 1; }; done
if [[ "$MODE" == compilar ]]; then
  [[ "$(uname -s)" == Darwin ]] || { echo "Compila este DMG en macOS."; exit 1; }
  SDK="$(xcrun --sdk macosx --show-sdk-version 2>/dev/null || true)"
  [[ "${SDK%%.*}" =~ ^[0-9]+$ ]] && (( ${SDK%%.*} >= 26 )) || { echo "Se requiere SDK macOS 26 o posterior. Detectado: ${SDK:-ninguno}. Usa el workflow incluido o una Mac compatible."; exit 1; }
  for cmd in rustup cargo node; do command -v "$cmd" >/dev/null || { echo "Falta $cmd"; exit 1; }; done
fi
mkdir -p "$WORK"
WORK="$(cd "$WORK" && pwd)"
REPO="$WORK/zed-i18n"
DIST="$BASE/dist"
if [[ ! -d "$REPO/.git" ]]; then
  [[ ! -e "$REPO" ]] || { echo "Carpeta no reconocida: $REPO"; exit 1; }
  git clone --depth 1 --branch v1.33.0-i18n.1 https://github.com/LI-NA/zed-i18n.git "$REPO"
fi
cd "$REPO"
[[ "$(git describe --tags --exact-match HEAD)" == v1.33.0-i18n.1 ]] || { echo "Versión de Zed-i18n incorrecta"; exit 1; }
uv sync --locked --python 3.12
if [[ ! -d .cache/zed/v1.33.0/.git ]]; then uv run --python 3.12 zed-i18n fetch-zed; fi
args=(--patch "$BASE/leeYa-1.33.0.patch" --arch "$ARCH" --dist "$DIST")
[[ "$MODE" != preparar ]] || args+=(--prepare-only)
export PYTHONPATH="$REPO${PYTHONPATH:+:$PYTHONPATH}"
uv run --python 3.12 python "$BASE/build.py" "${args[@]}" 2>&1 | tee "$WORK/compilacion.log"
