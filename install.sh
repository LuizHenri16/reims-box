#!/usr/bin/env bash
set -euo pipefail

# ReimsBox: preparacao leve e generica do Debian 13 para KVM + reims-vgpu
# Suporta desktops e notebooks com GPUs Intel, AMD Radeon e NVIDIA (RTX/GTX 16+).

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute este script como seu usuario comum (nao como root)."
  echo "Ele pedira sudo apenas quando necessario."
  exit 1
fi

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
TARGET_USER="${USER}"
REIMS_REPO="https://github.com/steelbrain/reims-vgpu.git"
REIMS_SRC="${HOME}/.local/src/reims-vgpu"
SKIP_REIMS=0
SKIP_PANEL=0
SKIP_NVIDIA=0

for arg in "$@"; do
  case "${arg}" in
    --skip-reims) SKIP_REIMS=1 ;;
    --skip-panel) SKIP_PANEL=1 ;;
    --skip-nvidia) SKIP_NVIDIA=1 ;;
    -h|--help)
      echo "Uso: ./install.sh [--skip-reims] [--skip-panel] [--skip-nvidia]"
      exit 0
      ;;
    *)
      echo "Opcao desconhecida: ${arg}"
      exit 1
      ;;
  esac
done

echo "==> [1/7] Verificando virtualizacao (VT-x / AMD-V) e kernel..."
echo "Host: $(hostname) | Kernel: $(uname -r)"
if ! grep -Eq 'vmx|svm' /proc/cpuinfo; then
  echo "AVISO: vmx/svm nao encontrado em /proc/cpuinfo. Ative VT-x (Intel) ou SVM Mode (AMD) na BIOS."
fi

echo "==> [2/7] Habilitando contrib / non-free / non-free-firmware no APT..."
if [[ -f /etc/apt/sources.list.d/debian.sources ]]; then
  for comp in contrib non-free non-free-firmware; do
    sudo sed -i -E "/^Components:/ { /(^|[[:space:]])${comp}([[:space:]]|\$)/! s/\$/ ${comp}/ }" /etc/apt/sources.list.d/debian.sources
  done
elif [[ -f /etc/apt/sources.list ]]; then
  for comp in contrib non-free non-free-firmware; do
    sudo sed -i -E "/^deb / { /(^|[[:space:]])${comp}([[:space:]]|\$)/! s/\$/ ${comp}/ }" /etc/apt/sources.list
  done
fi

echo "==> [3/7] Instalando base, kernel backports (>=7.2), audio, Vulkan e labwc..."
sudo tee /etc/apt/sources.list.d/trixie-backports.sources >/dev/null <<'EOF'
Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie-backports
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF
sudo apt-get update
sudo apt-get install -y -t trixie-backports linux-image-amd64 || echo "AVISO: nao foi possivel instalar kernel de trixie-backports; verifique com 'reims-ctl doctor'."
sudo apt-get install -y \
  ca-certificates \
  curl \
  git \
  python3 \
  pciutils \
  build-essential \
  pkg-config \
  qemu-utils \
  mesa-vulkan-drivers \
  vulkan-tools \
  libvulkan1 \
  firmware-linux-nonfree \
  firmware-misc-nonfree \
  firmware-iwlwifi \
  alsa-utils \
  pipewire \
  pipewire-alsa \
  pipewire-pulse \
  pulseaudio-utils \
  wireplumber \
  network-manager \
  labwc \
  cage \
  seatd \
  systemd-zram-generator \
  libwayland-client0 \
  libxkbcommon0 \
  python3-gi \
  gir1.2-webkit2-4.1

echo "==> [4/7] Detectando GPU e instalando drivers especificos..."
GPU_LINES="$(lspci | grep -iE 'VGA compatible controller|3D controller|Display controller' || true)"
echo "GPUs encontradas:"
echo "${GPU_LINES:-  (nenhuma via lspci)}"

if echo "${GPU_LINES}" | grep -qi 'intel'; then
  echo " -> Intel detectada: instalando intel-media-va-driver e firmware-sof-signed..."
  sudo apt-get install -y intel-media-va-driver firmware-sof-signed || true
fi

if echo "${GPU_LINES}" | grep -qiE 'amd|ati|radeon'; then
  echo " -> AMD Radeon detectada: instalando firmware-amd-graphics..."
  sudo apt-get install -y firmware-amd-graphics || true
fi

if echo "${GPU_LINES}" | grep -qi 'nvidia'; then
  # Checagem de Secure Boot (modulo NVIDIA nao carrega se Secure Boot estiver ativo sem assinatura)
  SB_ENABLED=0
  if command -v mokutil >/dev/null 2>&1; then
    if mokutil --sb-state 2>/dev/null | grep -qi 'SecureBoot enabled'; then
      SB_ENABLED=1
    fi
  else
    for sb_var in /sys/firmware/efi/efivars/SecureBoot-*; do
      if [[ -r "${sb_var}" ]]; then
        SB_BYTE="$(od -An -tx1 -j4 -N1 "${sb_var}" 2>/dev/null | tr -d ' \n' || true)"
        [[ "${SB_BYTE}" == "01" ]] && SB_ENABLED=1
      fi
    done
  fi
  if [[ "${SB_ENABLED}" -eq 1 ]]; then
    echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
    echo " AVISO CRITICO: Secure Boot esta ATIVADO nesta maquina!"
    echo " O driver proprietario NVIDIA pode NAO carregar com Secure Boot."
    echo " Desative o Secure Boot na BIOS se o Vulkan nao usar sua RTX/GTX."
    echo "!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!!"
  fi
  if [[ "${SKIP_NVIDIA}" -eq 1 ]]; then
    echo " -> NVIDIA detectada, pulando instalacao (--skip-nvidia)."
  else
    echo " -> NVIDIA detectada: instalando headers + driver oficial NVIDIA (debian13/cuda-keyring)..."
    sudo apt-get install -y -t trixie-backports linux-headers-amd64 || sudo apt-get install -y linux-headers-amd64 || true
    # O nvidia-driver 550 do trixie stable e antigo demais para kernels 7.x (backports).
    # Usamos o repositorio oficial da NVIDIA para Debian 13 (branches 580+/590+).
    CUDA_KEYRING_DEB="$(mktemp --suffix=.deb)"
    if curl -fsSL -o "${CUDA_KEYRING_DEB}" "https://developer.download.nvidia.com/compute/cuda/repos/debian13/x86_64/cuda-keyring_1.1-1_all.deb"; then
      sudo dpkg -i "${CUDA_KEYRING_DEB}"
      rm -f "${CUDA_KEYRING_DEB}"
      sudo apt-get update
      # nvidia-open e recomendado para Turing+ (GTX 16 / RTX 20/30/40/50)
      sudo apt-get install -y nvidia-open || sudo apt-get install -y cuda-drivers || \
        echo "AVISO: falha ao instalar driver oficial NVIDIA. Desative o Secure Boot na BIOS se necessario."
    else
      rm -f "${CUDA_KEYRING_DEB}"
      echo "AVISO: nao foi possivel baixar cuda-keyring da NVIDIA; tentando trixie-backports..."
      sudo apt-get install -y -t trixie-backports nvidia-driver nvidia-vulkan-icd || \
        sudo apt-get install -y nvidia-driver nvidia-vulkan-icd || \
        echo "AVISO: falha ao instalar nvidia-driver automaticamente."
    fi
  fi
fi

echo "==> [5/7] Configurando grupos, linger, ACPI silencioso, labwc e CLI 'reimsbox'..."
for grp in kvm render video seat audio; do
  if getent group "${grp}" >/dev/null 2>&1; then
    sudo usermod -aG "${grp}" "${TARGET_USER}"
  fi
done
sudo systemctl enable --now seatd >/dev/null 2>&1 || true
sudo systemctl enable --now NetworkManager >/dev/null 2>&1 || true
sudo loginctl enable-linger "${TARGET_USER}" >/dev/null 2>&1 || true

# Baixa latencia de audio no PipeWire (reduz delay no QEMU/macOS)
mkdir -p "${HOME}/.config/pipewire/pipewire.conf.d"
cat > "${HOME}/.config/pipewire/pipewire.conf.d/10-reimsbox-lowlatency.conf" <<'EOF'
context.properties = {
  default.clock.rate          = 48000
  default.clock.allowed-rates = [ 44100 48000 ]
  default.clock.quantum       = 256
  default.clock.min-quantum   = 128
  default.clock.max-quantum   = 512
}
EOF

if [[ -x "${PROJECT_DIR}/scripts/apply-host-tuning.sh" ]]; then
  "${PROJECT_DIR}/scripts/apply-host-tuning.sh" || echo "AVISO: nao foi possivel aplicar tuning sysctl."
else
  sudo tee /etc/sysctl.d/99-reims-quiet-acpi.conf >/dev/null <<'EOF'
kernel.printk = 3 4 1 3
EOF
  sudo sysctl -p /etc/sysctl.d/99-reims-quiet-acpi.conf >/dev/null 2>&1 || true
fi

# Auto-detecta a resolucao nativa da tela (fallback: 1920x1080)
DISP_RES="$(awk 'NR==1{print; exit}' /sys/class/drm/card*-eDP-*/modes /sys/class/drm/card*-*/modes 2>/dev/null || true)"
if [[ "${DISP_RES}" =~ ^([0-9]+)x([0-9]+)$ ]]; then
  DISP_W="${BASH_REMATCH[1]}"
  DISP_H="${BASH_REMATCH[2]}"
else
  DISP_W="1920"
  DISP_H="1080"
fi
echo "Resolucao detectada para labwc: ${DISP_W}x${DISP_H}"

mkdir -p "${HOME}/.config/labwc"
if [[ ! -f "${HOME}/.config/labwc/rc.xml" ]]; then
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
fi

# Instala atalho global 'reimsbox' para abrir a CLI de qualquer lugar
sudo tee /usr/local/bin/reimsbox >/dev/null <<EOF
#!/usr/bin/env bash
exec python3 "${PROJECT_DIR}/scripts/reimsbox-cli.py" "\$@"
EOF
sudo chmod +x /usr/local/bin/reimsbox

# Instala atalho global 'reimsbox-panel' para abrir o painel em tela cheia (WebKitGTK)
sudo tee /usr/local/bin/reimsbox-panel >/dev/null <<EOF
#!/usr/bin/env bash
exec bash "${PROJECT_DIR}/scripts/launch-panel.sh" "\$@"
EOF
sudo chmod +x /usr/local/bin/reimsbox-panel
mkdir -p "${HOME}/.config/reims-book"
touch "${HOME}/.config/reims-book/auto-cli"

echo "==> [6/7] Instalando reims-ctl (steelbrain/reims-vgpu)..."
if [[ "${SKIP_REIMS}" -eq 1 ]]; then
  echo "Pulando instalacao do reims-ctl (--skip-reims)."
else
  mkdir -p "$(dirname "${REIMS_SRC}")"
  if [[ -d "${REIMS_SRC}/.git" ]]; then
    echo "Atualizando repositorio em ${REIMS_SRC}..."
    git -C "${REIMS_SRC}" pull --ff-only
  else
    git clone "${REIMS_REPO}" "${REIMS_SRC}"
  fi

  if [[ -x "${REIMS_SRC}/scripts/install-ctl.sh" ]]; then
    (cd "${REIMS_SRC}" && ./scripts/install-ctl.sh --yes)
  else
    curl -fsSL https://raw.githubusercontent.com/steelbrain/reims-vgpu/master/scripts/get.sh | sh
  fi

  if ! grep -q '\.cargo/bin' "${HOME}/.profile" 2>/dev/null; then
    echo 'export PATH="$HOME/.cargo/bin:$PATH"' >> "${HOME}/.profile"
  fi
fi

echo "==> [7/7] Configurando painel web (porta 8088) e tema GRUB..."
if [[ "${SKIP_PANEL}" -eq 1 ]]; then
  echo "Pulando configuracao do painel web (--skip-panel)."
else
  mkdir -p "${HOME}/.local/state/reims-book"
  SERVICE_TMP="$(mktemp)"
  sed \
    -e "s|__USER__|${TARGET_USER}|g" \
    -e "s|__HOME__|${HOME}|g" \
    -e "s|__PROJECT_DIR__|${PROJECT_DIR}|g" \
    "${PROJECT_DIR}/panel/reims-panel.service" > "${SERVICE_TMP}"
  sudo install -m 0644 "${SERVICE_TMP}" /etc/systemd/system/reims-panel.service
  rm -f "${SERVICE_TMP}"
  sudo systemctl daemon-reload
  sudo systemctl enable --now reims-panel.service
fi

if [[ -x "${PROJECT_DIR}/scripts/install-grub-theme.sh" && -d /boot/grub ]]; then
  "${PROJECT_DIR}/scripts/install-grub-theme.sh" || echo "AVISO: nao foi possivel aplicar o tema GRUB."
fi

if [[ -x "${PROJECT_DIR}/scripts/install-plymouth-theme.sh" ]]; then
  "${PROJECT_DIR}/scripts/install-plymouth-theme.sh" || echo "AVISO: nao foi possivel aplicar o splash Plymouth."
fi

if [[ -x "${PROJECT_DIR}/scripts/enable-laptop-controls.sh" ]]; then
  "${PROJECT_DIR}/scripts/enable-laptop-controls.sh" || echo "AVISO: nao foi possivel configurar controles termicos/bateria."
fi

# Libera gerenciamento de Wi-Fi pelo NetworkManager (evita 'unmanaged' no painel)
if [[ -f /etc/network/interfaces ]] && grep -qE '^\s*(allow-hotplug|auto|iface)\s+wl' /etc/network/interfaces; then
  if [[ -z "${SSH_TTY:-}" && -x "${PROJECT_DIR}/scripts/enable-wifi-nm.sh" ]]; then
    "${PROJECT_DIR}/scripts/enable-wifi-nm.sh" --yes || echo "AVISO: migre o Wi-Fi depois com ${PROJECT_DIR}/scripts/enable-wifi-nm.sh"
  else
    echo " -> Wi-Fi em /etc/network/interfaces detectado."
    echo "    Para controlar pelo painel, rode localmente: ${PROJECT_DIR}/scripts/enable-wifi-nm.sh"
  fi
fi

HOST_IP="$(hostname -I 2>/dev/null | awk '{print $1}' || true)"
echo ""
echo "================================================================"
echo " ReimsBox instalado com sucesso!"
echo "================================================================"
echo " Reinicie para ativar kernel, drivers e grupos: sudo reboot"
echo ""
echo " Depois de reiniciar:"
echo "   - Abrir CLI interativa:  reimsbox"
echo "   - Painel visual (kiosk): reimsbox-panel  (Ctrl+Q para sair)"
echo "   - Ativar autoboot/CLI:   ${PROJECT_DIR}/scripts/enable-autostart.sh"
echo "   - Checar host:           reims-ctl doctor"
if [[ -n "${HOST_IP}" && "${SKIP_PANEL}" -eq 0 ]]; then
  echo "   - Painel web (celular):  http://${HOST_IP}:8088"
elif [[ "${SKIP_PANEL}" -eq 0 ]]; then
  echo "   - Painel web (celular):  http://<IP_DO_HOST>:8088"
fi
echo "================================================================"
