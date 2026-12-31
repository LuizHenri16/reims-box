#!/usr/bin/env bash
set -euo pipefail

# Compila e instala o ReimsBox Quick Control / Audio na barra de menus do macOS.
# - Controle rapido de volume PipeWire, mudo, saida de audio, presets EQ 5 bandas,
#   brilho e perfil termico direto da barra de menus (desktop e notebook).
# - Usa apenas Swift (Command Line Tools) — zero Homebrew / zero dependencias externas.
#
# Uso: ./macos/install-quickcontrol-menubar.sh [http://IP_DO_HOST:8088]

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
APP_DIR="${HOME}/Applications/ReimsBoxQuickControl.app"
BIN_PATH="${APP_DIR}/Contents/MacOS/ReimsBoxQuickControl"
PLIST_PATH="${APP_DIR}/Contents/Info.plist"
AGENT_PLIST="${HOME}/Library/LaunchAgents/local.reimsbox.quickcontrol.plist"

if [[ "$(uname -s)" != "Darwin" ]]; then
  echo "Erro: este script deve ser executado dentro da VM macOS."
  exit 1
fi

if ! command -v swiftc >/dev/null 2>&1; then
  echo "Erro: swiftc nao encontrado. Instale as Command Line Tools: xcode-select --install"
  exit 1
fi

if [[ "${1:-}" != "" ]]; then
  mkdir -p "${HOME}/.config"
  echo "${1}" > "${HOME}/.config/reimsbox-host"
  echo "==> Host salvo em ~/.config/reimsbox-host: ${1}"
fi

echo "==> Compilando ReimsBoxQuickControl.app..."
mkdir -p "${APP_DIR}/Contents/MacOS"
swiftc -O -framework Cocoa "${SCRIPT_DIR}/ReimsQuickControl.swift" -o "${BIN_PATH}"

cat > "${PLIST_PATH}" <<'EOF'
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>CFBundleExecutable</key>
  <string>ReimsBoxQuickControl</string>
  <key>CFBundleIdentifier</key>
  <string>local.reimsbox.quickcontrol</string>
  <key>CFBundleName</key>
  <string>ReimsBox Quick Control</string>
  <key>CFBundleShortVersionString</key>
  <string>1.0</string>
  <key>LSUIElement</key>
  <true/>
  <key>NSAppTransportSecurity</key>
  <dict>
    <key>NSAllowsArbitraryLoads</key>
    <true/>
    <key>NSAllowsLocalNetworking</key>
    <true/>
  </dict>
</dict>
</plist>
EOF

echo "==> Assinando app localmente (ad-hoc)..."
codesign --force --deep --sign - "${APP_DIR}" >/dev/null 2>&1 || true

echo "==> Configurando inicio automatico no login (LaunchAgent)..."
mkdir -p "${HOME}/Library/LaunchAgents"
cat > "${AGENT_PLIST}" <<EOF
<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0">
<dict>
  <key>Label</key>
  <string>local.reimsbox.quickcontrol</string>
  <key>ProgramArguments</key>
  <array>
    <string>${BIN_PATH}</string>
  </array>
  <key>RunAtLoad</key>
  <true/>
  <key>KeepAlive</key>
  <false/>
</dict>
</plist>
EOF

launchctl bootout "gui/$(id -u)" "${AGENT_PLIST}" >/dev/null 2>&1 || true
launchctl bootstrap "gui/$(id -u)" "${AGENT_PLIST}" >/dev/null 2>&1 || open "${APP_DIR}"

echo ""
echo "================================================================"
echo " ReimsBox Quick Control instalado na barra de menus!"
echo " App: ${APP_DIR}"
echo "================================================================"
