#!/usr/bin/env bash
set -euo pipefail
BASE="$(cd "$(dirname "$0")" && pwd)"
ROOT="$HOME/.leeya-native"
DEST="$HOME/Applications/Zed-i18n-leeYa-prueba.app"
case "${1:-ayuda}" in
  motor)
    shift
    python3 "$BASE/runtime/setup.py" "$@"
    ;;
  prueba)
    [[ "$#" == 2 ]] || { echo "Uso: bash instalar.sh prueba /ruta/al/DMG"; exit 2; }
    [[ "$(uname -s)" == Darwin ]] || { echo "Este instalador de prueba es para macOS."; exit 1; }
    [[ -x "$ROOT/bin/leeya" ]] || { echo "Primero ejecuta instalar.sh motor"; exit 1; }
    [[ ! -e "$DEST" ]] || { echo "Ya existe $DEST; ciérralo y muévelo antes de instalar otra prueba"; exit 1; }
    image="$2"
    [[ -f "$image" ]] || { echo "No existe $image"; exit 1; }
    mount="$(mktemp -d)"
    stage=""
    cleanup() {
      hdiutil detach "$mount" >/dev/null 2>&1 || true
      rmdir "$mount" 2>/dev/null || true
      if [[ -n "$stage" && -d "$stage" ]]; then rm -rf -- "$stage"; fi
    }
    trap cleanup EXIT
    hdiutil attach -readonly -nobrowse -mountpoint "$mount" "$image" >/dev/null
    app="$(find "$mount" -maxdepth 1 -type d -name '*.app' -print -quit)"
    [[ -n "$app" && -f "$app/Contents/MacOS/zed" ]] || { echo "DMG no reconocido"; exit 1; }
    lipo -verify_arch "$(uname -m)" "$app/Contents/MacOS/zed"
    # The patched action string must be in the binary; don't install an unrelated DMG.
    LC_ALL=C strings "$app/Contents/MacOS/zed" | grep -F 'leeya::ToggleReader' >/dev/null || { echo "El binario no contiene la acción de leeYa"; exit 1; }
    mkdir -p "$HOME/Applications"
    stage="$(mktemp -d "$HOME/Applications/.leeya-prueba.XXXXXX")"
    ditto "$app" "$stage/Prueba.app"
    codesign --verify --deep --strict "$stage/Prueba.app"
    mv "$stage/Prueba.app" "$DEST"
    echo "Copia de prueba: $DEST"
    echo "La instalación de Zed que ya tienes no se ha cambiado."
    ;;
  abrir)
    [[ -d "$DEST" ]] || { echo "Instala primero el DMG de prueba."; exit 1; }
    mkdir -p "$ROOT/zed-test"
    open -n "$DEST" --args --user-data-dir "$ROOT/zed-test"
    ;;
  *)
    cat <<'EOF'
leeYa · Parche para Zed-i18n 1.33.0-i18n.1
  bash instalar.sh motor                          Instalar motor privado
  bash instalar.sh prueba /ruta/al/paquete.dmg      Copia de prueba
  bash instalar.sh abrir                          Abrir con datos aislados
  bash compilar.sh preparar                       Aplicar parche al código fuente
  bash compilar.sh compilar                       Generar DMG (SDK macOS 26)
EOF
    ;;
esac
