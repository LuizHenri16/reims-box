#!/usr/bin/env bash
set -euo pipefail

# Aplica ajustes seguros de sysctl no host Debian 13 para melhor fluidez de VMs KVM + Vulkan.
# Uso: ./scripts/apply-host-tuning.sh

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

CONF="/etc/sysctl.d/99-reimsbox-tuning.conf"

echo "==> Aplicando otimizacoes seguras de kernel em ${CONF}..."
sudo tee "${CONF}" >/dev/null <<'EOF'
# ReimsBox: otimizacoes seguras para KVM + reims-vgpu (Vulkan)
# Reduz swap agressivo para manter a RAM da VM sempre quente
vm.swappiness = 10
# Mantem metadados de disco/arquivos em cache por mais tempo (melhora qcow2)
vm.vfs_cache_pressure = 50
# Garante margem de mapeamentos de memoria para Vulkan / QEMU
vm.max_map_count = 1048576
# Silencia avisos inofensivos de ACPI da BIOS no console (ex.: acpi-fan Samsung)
kernel.printk = 3 4 1 3
EOF

sudo sysctl -p "${CONF}"

echo ""
echo "Otimizacoes aplicadas com sucesso!"
