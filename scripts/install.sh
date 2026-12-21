#!/usr/bin/env bash
set -euo pipefail

# Instalador global de Cremy para Linux, macOS y Android/Termux
# Uso:
#   ./scripts/install.sh          # Instalación normal (wheel)
#   ./scripts/install.sh --dev    # Instalación editable para desarrollo

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_DIR="$(cd "$SCRIPT_DIR/.." && pwd)"
EDITABLE=0

for arg in "$@"; do
    case "$arg" in
        --dev|--editable|-e)
            EDITABLE=1
            ;;
        *)
            echo "Argumento desconocido: $arg" >&2
            echo "Uso: $0 [--dev]" >&2
            exit 1
            ;;
    esac
done

IS_TERMUX=0
if [ -n "${TERMUX_VERSION:-}" ] || [[ "${PREFIX:-}" == *"com.termux"* ]]; then
    IS_TERMUX=1
fi

echo "==> Instalando Cremy desde: $REPO_DIR"

# 1. Android / Termux (sin compilar keyring/cryptography; enlace en $PREFIX/bin/cremy)
if [ "$IS_TERMUX" -eq 1 ]; then
    VENV_DIR="$HOME/.local/share/cremy-venv"
    BIN_TARGET="${PREFIX}/bin/cremy"
    echo "==> Entorno Termux detectado. Creando venv en $VENV_DIR..."

    if [ ! -d "$VENV_DIR" ]; then
        python3 -m venv "$VENV_DIR"
    fi

    "$VENV_DIR/bin/pip" install --upgrade pip setuptools
    if [ "$EDITABLE" -eq 1 ]; then
        "$VENV_DIR/bin/pip" install --upgrade -e "$REPO_DIR"
    else
        "$VENV_DIR/bin/pip" install --upgrade "$REPO_DIR"
    fi

    ln -sf "$VENV_DIR/bin/cremy" "$BIN_TARGET"
    echo "==> ¡Listo! Ejecuta 'cremy --help' o 'cremy env' desde cualquier directorio."
    exit 0
fi

# 2. Linux / macOS con uv (recomendado)
if command -v uv >/dev/null 2>&1; then
    echo "==> Instalando globalmente con uv tool..."
    if [ "$EDITABLE" -eq 1 ]; then
        uv tool install --force --editable "${REPO_DIR}[keyring]"
    else
        uv tool install --force "${REPO_DIR}[keyring]"
    fi
    echo "==> ¡Listo! Ejecuta 'cremy --help' o 'cremy env' desde cualquier directorio."
    exit 0
fi

# 3. Linux / macOS con pipx
if command -v pipx >/dev/null 2>&1; then
    echo "==> Instalando globalmente con pipx..."
    if [ "$EDITABLE" -eq 1 ]; then
        pipx install --force --editable "${REPO_DIR}[keyring]"
    else
        pipx install --force "${REPO_DIR}[keyring]"
    fi
    echo "==> ¡Listo! Ejecuta 'cremy --help' o 'cremy env' desde cualquier directorio."
    exit 0
fi

# 4. Linux / macOS con python3 -m venv + ~/.local/bin/cremy
VENV_DIR="$HOME/.local/share/cremy-venv"
BIN_DIR="$HOME/.local/bin"
mkdir -p "$BIN_DIR"

echo "==> Creando entorno virtual aislado en $VENV_DIR..."
if [ ! -d "$VENV_DIR" ]; then
    python3 -m venv "$VENV_DIR"
fi

"$VENV_DIR/bin/pip" install --upgrade pip setuptools
INSTALL_SPEC="${REPO_DIR}[keyring]"
if [ "$EDITABLE" -eq 1 ]; then
    "$VENV_DIR/bin/pip" install --upgrade -e "$INSTALL_SPEC" || "$VENV_DIR/bin/pip" install --upgrade -e "$REPO_DIR"
else
    "$VENV_DIR/bin/pip" install --upgrade "$INSTALL_SPEC" || "$VENV_DIR/bin/pip" install --upgrade "$REPO_DIR"
fi

ln -sf "$VENV_DIR/bin/cremy" "$BIN_DIR/cremy"
echo "==> Enlace creado en $BIN_DIR/cremy"

if [[ ":$PATH:" != *":$BIN_DIR:"* ]]; then
    echo ""
    echo "Aviso: '$BIN_DIR' no está en tu PATH."
    echo "Agrega esta línea a tu ~/.bashrc o ~/.zshrc:"
    echo "  export PATH=\"\$HOME/.local/bin:\$PATH\""
fi

echo "==> ¡Listo! Ejecuta 'cremy --help' o 'cremy env' desde cualquier directorio."
