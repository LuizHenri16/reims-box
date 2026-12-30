#!/usr/bin/env bash
set -uo pipefail

# Script unico e idempotente para configurar ou reparar todo o host ReimsBox de uma vez.
# Pode ser chamado pelo install.sh, pelo reims-firstboot.sh, pela CLI (reimsbox repair)
# ou pelo botao "Reparar tudo" no painel web.
#
# Uso: ./scripts/setup-all.sh [--repair] [--skip-wifi]

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
REPAIR_MODE=0
SKIP_WIFI=0

for arg in "$@"; do
  case "${arg}" in
    --repair) REPAIR_MODE=1 ;;
    --skip-wifi) SKIP_WIFI=1 ;;
    -h|--help)
      echo "Uso: ./scripts/setup-all.sh [--repair] [--skip-wifi]"
      exit 0
      ;;
  esac
done

OK_COUNT=0
WARN_COUNT=0

run_step() {
  local label="$1"
  shift
  echo ""
  echo "--> ${label}"
  if "$@"; then
    echo "    [OK] ${label}"
    OK_COUNT=$((OK_COUNT + 1))
  else
    echo "    [AVISO] Falha em '${label}' (continuando proximas etapas...)"
    WARN_COUNT=$((WARN_COUNT + 1))
  fi
}

VENDOR="$(cat /sys/class/dmi/id/sys_vendor 2>/dev/null || true)"
PRODUCT="$(cat /sys/class/dmi/id/product_name 2>/dev/null || true)"
echo "================================================================"
echo " ReimsBox — Setup / Reparo Unificado do Host"
echo " Host: $(hostname) | DMI: ${VENDOR:-N/D} ${PRODUCT:-}"
echo " Kernel: $(uname -r) | Modo: $([[ "${REPAIR_MODE}" -eq 1 ]] && echo 'Reparo' || echo 'Inicial')"
echo "================================================================"

# Garante credencial sudo valida ANTES de rodar qualquer sub-script com 'sudo tee <<EOF'
# (evita travar esperando senha no stdin ou quando chamado sem TTY pelo painel web).
if ! sudo -n true >/dev/null 2>&1; then
  if [[ -t 0 ]]; then
    echo "==> Autenticacao sudo necessaria (solicitada uma unica vez):"
    sudo -v || { echo "Erro: falha na autenticacao sudo."; exit 1; }
  else
    echo "ERRO: sudo exige senha e esta execucao nao tem terminal interativo."
    echo "Rode no terminal/SSH: reimsbox repair"
    exit 1
  fi
fi
(while true; do sleep 45; sudo -n true >/dev/null 2>&1 || exit 0; done) &
SUDO_KEEPALIVE_PID=$!
trap 'kill "${SUDO_KEEPALIVE_PID}" >/dev/null 2>&1 || true' EXIT

# 1. Tuning de kernel (sysctl + zram + limite do journald)
if [[ -x "${SCRIPT_DIR}/apply-host-tuning.sh" ]]; then
  run_step "Tuning do host (sysctl + zram + journald)" "${SCRIPT_DIR}/apply-host-tuning.sh"
fi

# 2. Audio (PipeWire / WirePlumber / pulseaudio-utils / grupo audio)
ensure_audio() {
  for grp in audio input; do
    if getent group "${grp}" >/dev/null 2>&1; then
      sudo usermod -aG "${grp}" "${USER}" 2>/dev/null || true
    fi
  done
  mkdir -p "${HOME}/.config/pipewire/pipewire.conf.d"
  if [[ ! -f "${HOME}/.config/pipewire/pipewire.conf.d/10-reimsbox-lowlatency.conf" ]]; then
    cat > "${HOME}/.config/pipewire/pipewire.conf.d/10-reimsbox-lowlatency.conf" <<'EOF'
context.properties = {
  default.clock.rate          = 48000
  default.clock.allowed-rates = [ 44100 48000 ]
  default.clock.quantum       = 256
  default.clock.min-quantum   = 128
  default.clock.max-quantum   = 512
}
EOF
  fi
  systemctl --user enable --now pipewire pipewire-pulse wireplumber >/dev/null 2>&1 || true
  if [[ "${REPAIR_MODE}" -eq 1 ]]; then
    systemctl --user restart pipewire pipewire-pulse wireplumber >/dev/null 2>&1 || true
  fi
  # Eleva mixers ALSA de TODAS as placas (Master/PCM/Front/Speaker/Headphone) para 100% unmute
  # (evita mexer so na card 0 HDMI em desktops com GPU dedicada e corrige som mudo abaixo de ~55%).
  if command -v amixer >/dev/null 2>&1; then
    if [[ -r /proc/asound/cards ]]; then
      for card_id in $(awk '/^ *[0-9]+ /{print $1}' /proc/asound/cards); do
        for ctl in Master PCM Front Surround Center LFE Speaker Headphone; do
          amixer -c "${card_id}" -q sset "${ctl}" 100% unmute 2>/dev/null || true
        done
      done
    else
      for ctl in Master PCM Front Speaker Headphone; do
        amixer -q sset "${ctl}" 100% unmute 2>/dev/null || true
      done
    fi
    sudo alsactl store >/dev/null 2>&1 || true
  fi
}
run_step "Audio PipeWire / WirePlumber" ensure_audio

# 3. Compositor Sway + monitor / resolucao real (gera ~/.config/sway/config)
ensure_sway() {
  if ! command -v sway >/dev/null 2>&1; then
    if command -v apt-get >/dev/null 2>&1; then
      sudo apt-get update -qq && sudo apt-get install -y sway swayidle
    elif command -v pacman >/dev/null 2>&1; then
      sudo pacman -S --needed --noconfirm sway swayidle
    fi
  fi
}
run_step "Compositor Sway" ensure_sway
if [[ -x "${SCRIPT_DIR}/configure-display.sh" ]]; then
  run_step "Deteccao de monitor e sway/config" "${SCRIPT_DIR}/configure-display.sh" --write-rc
fi

# 4. Controles termicos e de bateria (notebook/DMI)
if [[ -x "${SCRIPT_DIR}/enable-laptop-controls.sh" ]]; then
  run_step "Controles termicos e bateria (DMI)" "${SCRIPT_DIR}/enable-laptop-controls.sh"
fi

# 5. Wi-Fi / NetworkManager (evita 'unmanaged'/'unavailable' e libera busca de redes no painel)
if [[ "${SKIP_WIFI}" -eq 0 && -x "${SCRIPT_DIR}/enable-wifi-nm.sh" ]]; then
  if sudo grep -rqE '^\s*(allow-hotplug|auto|iface)\s+wl' /etc/network/interfaces /etc/network/interfaces.d 2>/dev/null; then
    run_step "Migracao Wi-Fi para NetworkManager" "${SCRIPT_DIR}/enable-wifi-nm.sh" --yes
  else
    ensure_nm_perms() {
      if getent group netdev >/dev/null 2>&1; then
        sudo usermod -aG netdev "${USER}" 2>/dev/null || true
      fi
      if [[ -d /etc/polkit-1/rules.d ]]; then
        sudo tee /etc/polkit-1/rules.d/50-reimsbox-networkmanager.rules >/dev/null <<'EOF'
polkit.addRule(function(action, subject) {
    if (action.id.indexOf("org.freedesktop.NetworkManager.") === 0 &&
        subject.isInGroup("netdev")) {
        return polkit.Result.YES;
    }
});
EOF
        sudo chmod 0644 /etc/polkit-1/rules.d/50-reimsbox-networkmanager.rules
      fi
      sudo systemctl enable --now NetworkManager >/dev/null 2>&1 || true
    }
    run_step "Permissoes e servico NetworkManager" ensure_nm_perms
  fi
fi

# 6. mDNS (.local) + encaminhamento de portas SSH (Deskflow / LocalSend)
if [[ -x "${SCRIPT_DIR}/enable-port-forward.sh" ]]; then
  run_step "mDNS (.local) e port-forward SSH" "${SCRIPT_DIR}/enable-port-forward.sh"
fi

# 7. Boot Picker (rEFInd horizontal em UEFI, com tema GRUB como fallback Legacy/BIOS) e splash Plymouth
if [[ -d /sys/firmware/efi && -x "${SCRIPT_DIR}/install-refind-theme.sh" ]]; then
  run_step "Boot Picker horizontal rEFInd (ReimsBox)" "${SCRIPT_DIR}/install-refind-theme.sh" --hide-grub
elif [[ -x "${SCRIPT_DIR}/install-grub-theme.sh" && -d /boot/grub ]]; then
  run_step "Tema GRUB ReimsBox" "${SCRIPT_DIR}/install-grub-theme.sh"
fi
if [[ -x "${SCRIPT_DIR}/install-plymouth-theme.sh" ]]; then
  run_step "Splash Plymouth ReimsBox" "${SCRIPT_DIR}/install-plymouth-theme.sh"
fi

# 7. Servico do painel web (garante ativo no modo reparo)
if [[ "${REPAIR_MODE}" -eq 1 && -f /etc/systemd/system/reims-panel.service ]]; then
  run_step "Reiniciar servico reims-panel" sudo systemctl restart reims-panel.service
fi

# 8. Padroes de boot (preserva configuracao existente do usuario)
ensure_boot_defaults() {
  mkdir -p "${HOME}/.config/reims-book"
  if [[ ! -f "${HOME}/.config/reims-book/boot-mode" ]]; then
    echo panel > "${HOME}/.config/reims-book/boot-mode"
  fi
  if [[ -x "${SCRIPT_DIR}/enable-autostart.sh" && "${REPAIR_MODE}" -eq 0 ]]; then
    "${SCRIPT_DIR}/enable-autostart.sh" --cli-on || true
  fi
}
run_step "Padroes de boot e auto-CLI" ensure_boot_defaults

# 9. Desabilita reims-firstboot residual (evita loop em instalacoes vindas de ISOs antigas)
disable_stale_firstboot() {
  if systemctl is-enabled reims-firstboot.service >/dev/null 2>&1; then
    sudo systemctl disable reims-firstboot.service >/dev/null 2>&1 || true
  fi
  if [[ ! -f /var/lib/reims-book-firstboot.done ]]; then
    sudo touch /var/lib/reims-book-firstboot.done >/dev/null 2>&1 || true
  fi
}
run_step "Finalizar/desabilitar reims-firstboot antigo" disable_stale_firstboot

echo ""
echo "================================================================"
echo " Concluido! Etapas OK: ${OK_COUNT} | Avisos: ${WARN_COUNT}"
echo "================================================================"
if [[ "${WARN_COUNT}" -gt 0 ]]; then
  exit 1
fi
exit 0
