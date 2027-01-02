#!/usr/bin/env bash
set -euo pipefail

# Aplica ajustes seguros de sysctl no host Debian 13 para melhor fluidez de VMs KVM + Vulkan.
# Uso: ./scripts/apply-host-tuning.sh

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
# shellcheck source=scripts/lib-sudo.sh
source "${SCRIPT_DIR}/lib-sudo.sh"

reims_require_non_root

CONF="/etc/sysctl.d/99-reimsbox-tuning.conf"

echo "==> Aplicando otimizacoes seguras de kernel em ${CONF}..."
reims_sudo_write 0644 "${CONF}" <<'EOF'
# ReimsBox: otimizacoes seguras para KVM + reims-vgpu (Vulkan)
# Reduz swap agressivo para manter a RAM da VM sempre quente
vm.swappiness = 10
# Libera cache de metadados de forma equilibrada (evita aperto em hosts de 16 GB)
vm.vfs_cache_pressure = 100
# Melhora fluidez de I/O em discos qcow2 evitando engasgos por flush grande
vm.dirty_background_ratio = 5
vm.dirty_ratio = 15
# Otimiza zram (RAM): le 1 pagina por vez (sem read-ahead de 8 paginas de HD)
vm.page-cluster = 0
# Evita compactacao proativa de memoria em background causando micro-engasgos na VM
vm.compaction_proactiveness = 0
# Garante margem de mapeamentos de memoria para Vulkan / QEMU (recomendado upstream)
vm.max_map_count = 2097152
# Silencia avisos inofensivos de ACPI da BIOS no console (ex.: acpi-fan)
kernel.printk = 3 4 1 3
EOF

reims_sudo sysctl -p "${CONF}"

# Transparent Hugepages em modo madvise (melhora desempenho KVM sem desperdicar RAM)
if [[ -w /sys/kernel/mm/transparent_hugepage/enabled ]] || [[ -f /sys/kernel/mm/transparent_hugepage/enabled ]]; then
  echo madvise | reims_sudo tee /sys/kernel/mm/transparent_hugepage/enabled >/dev/null 2>&1 || true
  if [[ -d /etc/tmpfiles.d ]]; then
    reims_sudo_write 0644 /etc/tmpfiles.d/reimsbox-thp.conf <<'EOF'
w /sys/kernel/mm/transparent_hugepage/enabled - - - - madvise
EOF
  fi
fi

# Desativa damon_stat (telemetria de RAM ligada por padrao no kernel 7.3+ backports)
if [[ -f /sys/module/damon_stat/parameters/enabled ]]; then
  echo N | reims_sudo tee /sys/module/damon_stat/parameters/enabled >/dev/null 2>&1 || true
  if [[ -d /etc/tmpfiles.d ]]; then
    reims_sudo_write 0644 /etc/tmpfiles.d/reimsbox-damon.conf <<'EOF'
w /sys/module/damon_stat/parameters/enabled - - - - N
EOF
  fi
fi

# Configura zram (swap comprimida em RAM com zstd) para evitar OOM em picos da VM/Vulkan
ZRAM_CONF="/etc/systemd/zram-generator.conf"
if dpkg -s systemd-zram-generator >/dev/null 2>&1 || [[ -x /usr/lib/systemd/system-generators/zram-generator ]]; then
  echo "==> Configurando zram (zstd) em ${ZRAM_CONF}..."
  reims_sudo_write 0644 "${ZRAM_CONF}" <<'EOF'
[zram0]
zram-size = min(ram / 2, 4096)
compression-algorithm = zstd
swap-priority = 100
EOF
  reims_sudo systemctl daemon-reload
  reims_sudo systemctl start systemd-zram-setup@zram0.service >/dev/null 2>&1 || true
else
  echo "AVISO: systemd-zram-generator nao instalado; pulei zram (instale com: sudo apt-get install -y systemd-zram-generator)."
fi

# Limita uso de RAM e disco do journald
JOURNAL_CONF="/etc/systemd/journald.conf.d/10-reimsbox.conf"
echo "==> Limitando uso do systemd-journald em ${JOURNAL_CONF}..."
reims_sudo_write 0644 "${JOURNAL_CONF}" <<'EOF'
[Journal]
RuntimeMaxUse=16M
SystemMaxUse=64M
EOF
reims_sudo systemctl restart systemd-journald >/dev/null 2>&1 || true

echo ""
echo "Otimizacoes aplicadas com sucesso!"
