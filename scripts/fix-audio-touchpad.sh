#!/usr/bin/env bash
set -euo pipefail

# Corrige audio (SOF / PipeWire / ALSA) e touchpad (tap-to-click via Sway).
# Uso: ./scripts/fix-audio-touchpad.sh

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"

echo "==> [1/4] Instalando firmware de audio Intel SOF, PipeWire/ALSA e compositor Sway..."
sudo apt-get update
sudo apt-get install -y \
  firmware-sof-signed \
  alsa-utils \
  pipewire \
  pipewire-alsa \
  pipewire-pulse \
  pulseaudio-utils \
  wireplumber \
  sway \
  swayidle

echo "==> [2/4] Adicionando usuario '${USER}' aos grupos 'audio' e 'input' (gestos multitouch)..."
for grp in audio input; do
  if getent group "${grp}" >/dev/null 2>&1; then
    sudo usermod -aG "${grp}" "${USER}"
  fi
done

echo "==> [3/4] Detectando resolucao da tela e configurando Sway (tap-to-click + tela cheia)..."
if [[ -x "${SCRIPT_DIR}/configure-display.sh" ]]; then
  "${SCRIPT_DIR}/configure-display.sh" --write-rc
fi

echo "==> [4/4] Habilitando PipeWire/WirePlumber para o usuario..."
systemctl --user enable --now pipewire pipewire-pulse wireplumber >/dev/null 2>&1 || true

echo ""
echo "================================================================"
echo " Placas de som detectadas agora (aplay -l):"
aplay -l || true
echo "================================================================"
echo " Pronto! Reinicie o computador (sudo reboot) para carregar:"
echo "   - firmware-sof-signed (audio Intel 12a geracao)"
echo "   - grupo audio"
echo "   - Sway com tap-to-click no touchpad"
echo ""
echo " Se o som ainda sair mudo apos reiniciar, rode:"
echo "   alsamixer   (F6 -> escolha a placa SOF/Intel, aperte M em Master/Speaker)"
echo "================================================================"
