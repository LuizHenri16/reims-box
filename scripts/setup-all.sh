#!/usr/bin/env bash
set -uo pipefail

# Script unico e idempotente para configurar ou reparar todo o host ReimsBox de uma vez.
# Pode ser chamado pelo install.sh, pelo reims-firstboot.sh, pela CLI (reimsbox repair)
# ou pelo botao "Reparar tudo" no painel web.
#
# Uso: ./scripts/setup-all.sh [--repair] [--skip-wifi]

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib-sudo.sh
source "${SCRIPT_DIR}/lib-sudo.sh"
# shellcheck source=scripts/lib-paths.sh
source "${SCRIPT_DIR}/lib-paths.sh"

reims_require_non_root
reims_init_paths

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

# Garante credencial sudo valida uma unica vez via lib-sudo.sh
reims_ensure_sudo || exit 1
reims_start_sudo_keepalive
trap 'reims_stop_sudo_keepalive' EXIT

# 1. Tuning de kernel (sysctl + zram + limite do journald)
if [[ -x "${SCRIPT_DIR}/apply-host-tuning.sh" ]]; then
  run_step "Tuning do host (sysctl + zram + journald)" "${SCRIPT_DIR}/apply-host-tuning.sh"
fi

# 2. Audio (PipeWire / WirePlumber / pulseaudio-utils / grupo audio)
ensure_audio() {
  for grp in audio input; do
    if getent group "${grp}" >/dev/null 2>&1; then
      reims_sudo usermod -aG "${grp}" "${USER}" 2>/dev/null || true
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
    reims_sudo alsactl store >/dev/null 2>&1 || true
  fi
}
run_step "Audio PipeWire / WirePlumber" ensure_audio

# 3. Compositor Sway + monitor / resolucao real (gera ~/.config/sway/config)
ensure_sway() {
  if ! command -v sway >/dev/null 2>&1; then
    if command -v apt-get >/dev/null 2>&1; then
      reims_sudo apt-get update -qq && reims_sudo apt-get install -y sway swayidle
    elif command -v pacman >/dev/null 2>&1; then
      reims_sudo pacman -S --needed --noconfirm sway swayidle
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
  if reims_sudo grep -rqE '^\s*(allow-hotplug|auto|iface)\s+wl' /etc/network/interfaces /etc/network/interfaces.d 2>/dev/null; then
    run_step "Migracao Wi-Fi para NetworkManager" "${SCRIPT_DIR}/enable-wifi-nm.sh" --yes
  else
    ensure_nm_perms() {
      if getent group netdev >/dev/null 2>&1; then
        reims_sudo usermod -aG netdev "${USER}" 2>/dev/null || true
      fi
      if [[ -d /etc/polkit-1/rules.d ]]; then
        reims_sudo_write 0644 /etc/polkit-1/rules.d/50-reimsbox-networkmanager.rules <<'EOF'
polkit.addRule(function(action, subject) {
    if (action.id.indexOf("org.freedesktop.NetworkManager.") === 0 &&
        subject.isInGroup("netdev")) {
        return polkit.Result.YES;
    }
});
EOF
      fi
      reims_sudo systemctl enable --now NetworkManager >/dev/null 2>&1 || true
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

# 8. Servico do painel web (garante ativo no modo reparo)
if [[ "${REPAIR_MODE}" -eq 1 && -f /etc/systemd/system/reims-panel.service ]]; then
  run_step "Reiniciar servico reims-panel" reims_sudo systemctl restart reims-panel.service
fi

# 9. Padroes de boot (preserva configuracao existente do usuario)
ensure_boot_defaults() {
  mkdir -p "${REIMS_CFG_DIR}"
  if [[ ! -f "${REIMS_CFG_DIR}/boot-mode" ]]; then
    echo panel > "${REIMS_CFG_DIR}/boot-mode"
  fi
  if [[ -x "${SCRIPT_DIR}/enable-autostart.sh" && "${REPAIR_MODE}" -eq 0 ]]; then
    "${SCRIPT_DIR}/enable-autostart.sh" --cli-on || true
  fi
}
run_step "Padroes de boot e auto-CLI" ensure_boot_defaults

# 10. Desabilita reims-firstboot residual (evita loop em instalacoes vindas de ISOs)
disable_stale_firstboot() {
  if systemctl is-enabled reims-firstboot.service >/dev/null 2>&1; then
    reims_sudo systemctl disable reims-firstboot.service >/dev/null 2>&1 || true
  fi
  for mk in /var/lib/reims-box-firstboot.done /var/lib/reims-book-firstboot.done; do
    if [[ ! -f "${mk}" ]]; then
      reims_sudo touch "${mk}" >/dev/null 2>&1 || true
    fi
  done
}
run_step "Finalizar/desabilitar reims-firstboot" disable_stale_firstboot

echo ""
echo "================================================================"
echo " Concluido! Etapas OK: ${OK_COUNT} | Avisos: ${WARN_COUNT}"
echo "================================================================"
if [[ "${WARN_COUNT}" -gt 0 ]]; then
  exit 1
fi
exit 0
