#!/usr/bin/env bash
set -euo pipefail

# Corrige audio (Intel Alder Lake SOF) e touchpad (tap-to-click via labwc) no Galaxy Book2.
# Uso: ./scripts/fix-audio-touchpad.sh

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

echo "==> [1/4] Instalando firmware de audio Intel SOF, PipeWire/ALSA e compositor leve labwc..."
sudo apt-get update
sudo apt-get install -y \
  firmware-sof-signed \
  alsa-utils \
  pipewire \
  pipewire-alsa \
  pipewire-pulse \
  pulseaudio-utils \
  wireplumber \
  labwc

echo "==> [2/4] Adicionando usuario '${USER}' ao grupo 'audio'..."
if getent group audio >/dev/null 2>&1; then
  sudo usermod -aG audio "${USER}"
fi

echo "==> [3/4] Detectando resolucao da tela e configurando labwc (tap-to-click + tela cheia)..."
DISP_RES="$(awk 'NR==1{print; exit}' /sys/class/drm/card*-eDP-*/modes /sys/class/drm/card*-*/modes 2>/dev/null || true)"
if [[ "${DISP_RES}" =~ ^([0-9]+)x([0-9]+)$ ]]; then
  DISP_W="${BASH_REMATCH[1]}"
  DISP_H="${BASH_REMATCH[2]}"
else
  DISP_W="1920"
  DISP_H="1080"
fi
echo "Resolucao detectada: ${DISP_W}x${DISP_H}"

mkdir -p "${HOME}/.config/labwc"
cat > "${HOME}/.config/labwc/rc.xml" <<EOF
<?xml version="1.0"?>
<labwc_config>
  <core>
    <decoration>server</decoration>
    <gap>0</gap>
  </core>
  <windowRules>
    <windowRule identifier="*" serverDecoration="no">
      <action name="MoveTo" x="0" y="0"/>
      <action name="ResizeTo" width="${DISP_W}" height="${DISP_H}"/>
    </windowRule>
  </windowRules>
  <libinput>
    <device category="touchpad">
      <tap>yes</tap>
      <tapButtonMap>lrm</tapButtonMap>
      <naturalScroll>yes</naturalScroll>
      <middleEmulation>yes</middleEmulation>
    </device>
  </libinput>
  <keyboard>
    <default />
    <!-- Limpa atalhos do labwc para passar tudo direto ao macOS -->
    <keybind key="A-Tab"><action name="None" /></keybind>
    <keybind key="A-S-Tab"><action name="None" /></keybind>
    <keybind key="A-space"><action name="None" /></keybind>
    <keybind key="A-F4"><action name="None" /></keybind>
    <keybind key="A-F11"><action name="None" /></keybind>
    <keybind key="W-Tab"><action name="None" /></keybind>
    <keybind key="W-space"><action name="None" /></keybind>
    <repeatRate>35</repeatRate>
    <repeatDelay>400</repeatDelay>
  </keyboard>
</labwc_config>
EOF

echo "==> [4/4] Habilitando PipeWire/WirePlumber para o usuario..."
systemctl --user enable --now pipewire pipewire-pulse wireplumber >/dev/null 2>&1 || true

echo ""
echo "================================================================"
echo " Placas de som detectadas agora (aplay -l):"
aplay -l || true
echo "================================================================"
echo " Pronto! Reinicie o Galaxy Book2 (sudo reboot) para carregar:"
echo "   - firmware-sof-signed (audio Intel 12a geracao)"
echo "   - grupo audio"
echo "   - labwc com tap-to-click no touchpad"
echo ""
echo " Se o som ainda sair mudo apos reiniciar, rode:"
echo "   alsamixer   (F6 -> escolha a placa SOF/Intel, aperte M em Master/Speaker)"
echo "================================================================"
