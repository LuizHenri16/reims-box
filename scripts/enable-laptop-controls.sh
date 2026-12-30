#!/usr/bin/env bash
set -euo pipefail

# Permite que o painel web ReimsBox ajuste perfil termico (platform_profile) e
# limite de carga da bateria (charge_control_end_threshold) sem pedir sudo.
# Uso: ./scripts/enable-laptop-controls.sh

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

VENDOR="$(cat /sys/class/dmi/id/sys_vendor 2>/dev/null || true)"
PRODUCT="$(cat /sys/class/dmi/id/product_name 2>/dev/null || true)"
echo "==> Hardware detectado: ${VENDOR:-desconhecido} ${PRODUCT:-}"

if echo "${VENDOR}" | grep -qi 'samsung'; then
  echo "==> Notebook Samsung detectado: carregando modulo samsung_galaxybook (se disponivel no kernel)..."
  sudo -n modprobe samsung_galaxybook 2>/dev/null || sudo modprobe samsung_galaxybook 2>/dev/null || true
fi

# Em desktops sem bateria, sem platform_profile e sem backlight, pula regras udev/servico de notebook
HAS_BAT=0
HAS_PROF=0
HAS_BL=0
ls /sys/class/power_supply/BAT* >/dev/null 2>&1 && HAS_BAT=1
[[ -e /sys/firmware/acpi/platform_profile ]] && HAS_PROF=1
ls /sys/class/backlight/*/brightness >/dev/null 2>&1 && HAS_BL=1
if [[ "${HAS_BAT}" -eq 0 && "${HAS_PROF}" -eq 0 && "${HAS_BL}" -eq 0 ]]; then
  echo " -> Nenhuma bateria, platform_profile nem backlight expostos (desktop). Pulando regras udev de notebook."
  exit 0
fi

echo "==> Criando regra udev /etc/udev/rules.d/99-reimsbox-power.rules..."
if ! sudo -n true >/dev/null 2>&1; then
  if [[ -t 0 ]]; then
    sudo -v
  else
    echo "AVISO: sudo exige senha sem terminal interativo; rode manualmente: ./scripts/enable-laptop-controls.sh"
    exit 0
  fi
fi
sudo tee /etc/udev/rules.d/99-reimsbox-power.rules >/dev/null <<'EOF'
# Permite ao grupo video ajustar limite de carga da bateria, perfil termico ACPI e brilho da tela
ACTION=="add|change", SUBSYSTEM=="power_supply", KERNEL=="BAT*", TEST=="charge_control_end_threshold", RUN+="/bin/chgrp video /sys%p/charge_control_end_threshold", RUN+="/bin/chmod g+w /sys%p/charge_control_end_threshold"
ACTION=="add|change", SUBSYSTEM=="backlight", TEST=="brightness", RUN+="/bin/chgrp video /sys%p/brightness", RUN+="/bin/chmod g+w /sys%p/brightness"
EOF

# Ajusta permissao imediata no boot atual
for f in /sys/class/power_supply/BAT*/charge_control_end_threshold /sys/firmware/acpi/platform_profile /sys/class/backlight/*/brightness /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor /sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference; do
  if [[ -e "${f}" ]]; then
    sudo chgrp video "${f}" 2>/dev/null || true
    sudo chmod g+w "${f}" 2>/dev/null || true
    [[ "${f}" == */cpu0/* || "${f}" != */cpu*/* ]] && echo " -> Liberado para grupo 'video': ${f}"
  fi
done

sudo tee /etc/systemd/system/reimsbox-power-perms.service >/dev/null <<'EOF'
[Unit]
Description=ReimsBox writable permissions for ACPI platform_profile, battery threshold, backlight and CPU EPP
After=multi-user.target

[Service]
Type=oneshot
ExecStart=/bin/sh -c 'for f in /sys/class/power_supply/BAT*/charge_control_end_threshold /sys/firmware/acpi/platform_profile /sys/class/backlight/*/brightness /sys/devices/system/cpu/cpu*/cpufreq/scaling_governor /sys/devices/system/cpu/cpu*/cpufreq/energy_performance_preference; do [ -e "$f" ] && chgrp video "$f" && chmod g+w "$f"; done; exit 0'
RemainAfterExit=yes

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now reimsbox-power-perms.service
sudo udevadm control --reload-rules >/dev/null 2>&1 || true

echo ""
echo "================================================================"
echo " Status detectado:"
echo " - Bateria:"
ls -d /sys/class/power_supply/BAT* 2>/dev/null || echo "   (nenhuma bateria)"
echo " - Limite de carga:"
cat /sys/class/power_supply/BAT*/charge_control_end_threshold 2>/dev/null || echo "   (nao exposto)"
echo " - Perfil termico (platform_profile):"
cat /sys/firmware/acpi/platform_profile 2>/dev/null || echo "   (nao exposto)"
echo " - Perfis disponiveis:"
cat /sys/firmware/acpi/platform_profile_choices 2>/dev/null || echo "   (nao exposto)"
echo " - Ventoinhas (hwmon):"
grep -H . /sys/class/hwmon/hwmon*/fan*_input 2>/dev/null || echo "   (nenhum sensor RPM exposto)"
echo "================================================================"
