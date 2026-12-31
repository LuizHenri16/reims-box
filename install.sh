#!/usr/bin/env bash
set -euo pipefail

# ReimsBox: preparacao leve e generica do Debian 13 para KVM + reims-vgpu
# Suporta desktops e notebooks com GPUs Intel, AMD Radeon e NVIDIA (RTX/GTX 16+).

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib-sudo.sh
source "${PROJECT_DIR}/scripts/lib-sudo.sh"
# shellcheck source=scripts/lib-paths.sh
source "${PROJECT_DIR}/scripts/lib-paths.sh"

reims_require_non_root
reims_init_paths

TARGET_USER="${USER}"
REIMS_REPO="https://github.com/steelbrain/reims-vgpu.git"
REIMS_PINNED_VERSION="${REIMS_VERSION:-2026-12-28.5b25cbd}"
REIMS_SRC="${HOME}/.local/src/reims-vgpu"
SKIP_REIMS=0
SKIP_PANEL=0
SKIP_NVIDIA=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --skip-reims) SKIP_REIMS=1; shift ;;
    --skip-panel) SKIP_PANEL=1; shift ;;
    --skip-nvidia) SKIP_NVIDIA=1; shift ;;
    --reims-version)
      REIMS_PINNED_VERSION="${2:-${REIMS_PINNED_VERSION}}"
      shift 2
      ;;
    --reims-version=*)
      REIMS_PINNED_VERSION="${1#*=}"
      shift
      ;;
    -h|--help)
      echo "Uso: ./install.sh [--skip-reims] [--skip-panel] [--skip-nvidia] [--reims-version TAG|master]"
      exit 0
      ;;
    *)
      echo "Opcao desconhecida: $1"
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
    reims_sudo sed -i -E "/^Components:/ { /(^|[[:space:]])${comp}([[:space:]]|\$)/! s/\$/ ${comp}/ }" /etc/apt/sources.list.d/debian.sources
  done
elif [[ -f /etc/apt/sources.list ]]; then
  for comp in contrib non-free non-free-firmware; do
    reims_sudo sed -i -E "/^deb / { /(^|[[:space:]])${comp}([[:space:]]|\$)/! s/\$/ ${comp}/ }" /etc/apt/sources.list
  done
fi

echo "==> [3/7] Instalando base, kernel backports (>=7.2), audio, Vulkan e Sway..."
reims_sudo_write 0644 /etc/apt/sources.list.d/trixie-backports.sources <<'EOF'
Types: deb
URIs: http://deb.debian.org/debian
Suites: trixie-backports
Components: main contrib non-free non-free-firmware
Signed-By: /usr/share/keyrings/debian-archive-keyring.gpg
EOF
reims_sudo apt-get update
reims_sudo apt-get install -y -t trixie-backports linux-image-amd64 || echo "AVISO: nao foi possivel instalar kernel de trixie-backports; verifique com 'reims-ctl doctor'."
reims_sudo apt-get install -y \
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
  avahi-daemon \
  libnss-mdns \
  sway \
  swayidle \
  wlr-randr \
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
  reims_sudo apt-get install -y intel-media-va-driver firmware-sof-signed || true
fi

if echo "${GPU_LINES}" | grep -qiE 'amd|ati|radeon'; then
  echo " -> AMD Radeon detectada: instalando firmware-amd-graphics..."
  reims_sudo apt-get install -y firmware-amd-graphics || true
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
    reims_sudo apt-get install -y -t trixie-backports linux-headers-amd64 || reims_sudo apt-get install -y linux-headers-amd64 || true
    # O nvidia-driver 550 do trixie stable e antigo demais para kernels 7.x (backports).
    # Usamos o repositorio oficial da NVIDIA para Debian 13 (branches 580+/590+).
    CUDA_KEYRING_DEB="$(mktemp --suffix=.deb)"
    if curl -fsSL -o "${CUDA_KEYRING_DEB}" "https://developer.download.nvidia.com/compute/cuda/repos/debian13/x86_64/cuda-keyring_1.1-1_all.deb"; then
      reims_sudo dpkg -i "${CUDA_KEYRING_DEB}"
      rm -f "${CUDA_KEYRING_DEB}"
      reims_sudo apt-get update
      # nvidia-open e recomendado para Turing+ (GTX 16 / RTX 20/30/40/50)
      reims_sudo apt-get install -y nvidia-open || reims_sudo apt-get install -y cuda-drivers || \
        echo "AVISO: falha ao instalar driver oficial NVIDIA. Desative o Secure Boot na BIOS se necessario."
    else
      rm -f "${CUDA_KEYRING_DEB}"
      echo "AVISO: nao foi possivel baixar cuda-keyring da NVIDIA; tentando trixie-backports..."
      reims_sudo apt-get install -y -t trixie-backports nvidia-driver nvidia-vulkan-icd || \
        reims_sudo apt-get install -y nvidia-driver nvidia-vulkan-icd || \
        echo "AVISO: falha ao instalar nvidia-driver automaticamente."
    fi
  fi
fi

echo "==> [5/7] Configurando grupos, linger, ACPI silencioso, Sway e CLI 'reimsbox'..."
for grp in kvm render video seat audio input; do
  if getent group "${grp}" >/dev/null 2>&1; then
    reims_sudo usermod -aG "${grp}" "${TARGET_USER}"
  fi
done
reims_sudo systemctl enable --now seatd >/dev/null 2>&1 || true
reims_sudo systemctl enable --now NetworkManager >/dev/null 2>&1 || true
reims_sudo loginctl enable-linger "${TARGET_USER}" >/dev/null 2>&1 || true

# Garante PipeWire/WirePlumber habilitados (audio + microfone)
systemctl --user enable --now pipewire pipewire-pulse wireplumber >/dev/null 2>&1 || true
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
  reims_sudo_write 0644 /etc/sysctl.d/99-reims-quiet-acpi.conf <<'EOF'
kernel.printk = 3 4 1 3
EOF
  reims_sudo sysctl -p /etc/sysctl.d/99-reims-quiet-acpi.conf >/dev/null 2>&1 || true
fi

# Auto-detecta a resolucao nativa do conector conectado (fallback: 1920x1080)
# e usa o helper unificado configure-display.sh (que tambem re-detecta no runtime apos reboot).
if [[ -x "${PROJECT_DIR}/scripts/configure-display.sh" ]]; then
  "${PROJECT_DIR}/scripts/configure-display.sh" --write-rc || true
fi

# Instala atalho global 'reimsbox' para abrir a CLI de qualquer lugar
reims_sudo_write 0755 /usr/local/bin/reimsbox <<EOF
#!/usr/bin/env bash
exec python3 "${PROJECT_DIR}/scripts/reimsbox-cli.py" "\$@"
EOF

# Instala atalho global 'reimsbox-panel' para abrir o painel em tela cheia (WebKitGTK)
reims_sudo_write 0755 /usr/local/bin/reimsbox-panel <<EOF
#!/usr/bin/env bash
exec bash "${PROJECT_DIR}/scripts/launch-panel.sh" "\$@"
EOF
mkdir -p "${REIMS_CFG_DIR}"
touch "${REIMS_CFG_DIR}/auto-cli"

echo "==> [6/7] Instalando reims-ctl (steelbrain/reims-vgpu · versao: ${REIMS_PINNED_VERSION})..."
if [[ "${SKIP_REIMS}" -eq 1 ]]; then
  echo "Pulando instalacao do reims-ctl (--skip-reims)."
else
  mkdir -p "$(dirname "${REIMS_SRC}")"
  if [[ -d "${REIMS_SRC}/.git" ]]; then
    echo "Atualizando repositorio em ${REIMS_SRC}..."
    git -C "${REIMS_SRC}" fetch --tags origin master
    if [[ "${REIMS_PINNED_VERSION}" == "master" ]]; then
      git -C "${REIMS_SRC}" checkout master
      git -C "${REIMS_SRC}" pull --ff-only origin master
    else
      git -C "${REIMS_SRC}" checkout "${REIMS_PINNED_VERSION}" || {
        echo "AVISO: tag '${REIMS_PINNED_VERSION}' nao encontrada; mantendo branch atual."
      }
    fi
  else
    if [[ "${REIMS_PINNED_VERSION}" == "master" ]]; then
      git clone "${REIMS_REPO}" "${REIMS_SRC}"
    else
      git clone --branch "${REIMS_PINNED_VERSION}" --depth 1 "${REIMS_REPO}" "${REIMS_SRC}" || \
        git clone "${REIMS_REPO}" "${REIMS_SRC}"
    fi
  fi

  if [[ -x "${REIMS_SRC}/scripts/install-ctl.sh" ]]; then
    (cd "${REIMS_SRC}" && ./scripts/install-ctl.sh --yes)
  else
    curl -fsSL https://raw.githubusercontent.com/steelbrain/reims-vgpu/master/scripts/get.sh | sh -s -- --channel stable
  fi

  if ! grep -q '\.cargo/bin' "${HOME}/.profile" 2>/dev/null; then
    echo 'export PATH="$HOME/.cargo/bin:$PATH"' >> "${HOME}/.profile"
  fi
fi

echo "==> [7/7] Configurando painel web (porta 8088) e tema GRUB..."
if [[ "${SKIP_PANEL}" -eq 1 ]]; then
  echo "Pulando configuracao do painel web (--skip-panel)."
else
  mkdir -p "${REIMS_STATE_DIR}"
  SERVICE_TMP="$(mktemp)"
  sed \
    -e "s|__USER__|${TARGET_USER}|g" \
    -e "s|__HOME__|${HOME}|g" \
    -e "s|__PROJECT_DIR__|${PROJECT_DIR}|g" \
    "${PROJECT_DIR}/panel/reims-panel.service" > "${SERVICE_TMP}"
  reims_sudo install -m 0644 "${SERVICE_TMP}" /etc/systemd/system/reims-panel.service
  rm -f "${SERVICE_TMP}"
  reims_sudo systemctl daemon-reload
  reims_sudo systemctl enable --now reims-panel.service
fi

if [[ -x "${PROJECT_DIR}/scripts/setup-all.sh" ]]; then
  if [[ -n "${SSH_TTY:-}" ]]; then
    "${PROJECT_DIR}/scripts/setup-all.sh" --skip-wifi || echo "AVISO: algumas etapas reportaram avisos (rode './scripts/setup-all.sh --repair' localmente)."
  else
    "${PROJECT_DIR}/scripts/setup-all.sh" || echo "AVISO: algumas etapas reportaram avisos (veja acima ou rode './scripts/setup-all.sh --repair')."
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
