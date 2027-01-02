#!/usr/bin/env bash
set -euo pipefail

# Coleta um snapshot somente-leitura de metricas do host para comparar
# desempenho (baseline vs ajustes vs vGPU OS) em formato Markdown.
# Uso: ./scripts/bench-host.sh [nome-da-vm]

VM_NAME="${1:-mac}"
VM_TOML="${HOME}/.local/share/reims-ctl/vms/${VM_NAME}/vm.toml"

echo "## Snapshot de Desempenho — ReimsBox Host"
echo ""
echo "- **Data:** $(date -Iseconds 2>/dev/null || date)"
echo "- **Host:** $(hostname)"
echo "- **Kernel:** \`$(uname -r)\`"
if command -v reims-ctl >/dev/null 2>&1; then
  echo "- **reims-ctl:** \`$(reims-ctl --version 2>/dev/null | head -n 1 || echo desconhecido)\`"
else
  echo "- **reims-ctl:** nao encontrado no PATH"
fi

if command -v vulkaninfo >/dev/null 2>&1; then
  VK_SUMMARY="$(vulkaninfo --summary 2>/dev/null | awk -F= '/deviceName|driverInfo|apiVersion/ {gsub(/^[[:space:]]+|[[:space:]]+$/, "", $2); print $1"="$2}' | head -n 6 | tr '\n' ' ' || true)"
  [[ -n "${VK_SUMMARY}" ]] && echo "- **Vulkan:** ${VK_SUMMARY}"
fi

echo ""
echo "### Kernel / Memoria / Swap"
echo ""
for k in max_map_count swappiness dirty_ratio dirty_background_ratio vfs_cache_pressure page-cluster compaction_proactiveness; do
  if [[ -r "/proc/sys/vm/${k}" ]]; then
    echo "- \`vm.${k}\` = \`$(cat "/proc/sys/vm/${k}")\`"
  fi
done
if [[ -r /sys/kernel/mm/transparent_hugepage/enabled ]]; then
  echo "- \`THP\` = \`$(cat /sys/kernel/mm/transparent_hugepage/enabled)\`"
fi
if [[ -e /dev/udmabuf ]]; then
  echo "- \`/dev/udmabuf\` = \`$(ls -l /dev/udmabuf)\`"
fi
if [[ -r /proc/swaps ]]; then
  echo ""
  echo '```'
  cat /proc/swaps
  echo '```'
fi
if command -v free >/dev/null 2>&1; then
  echo '```'
  free -h
  echo '```'
fi

echo ""
echo "### CPU / Energia / Temperatura"
echo ""
GOV="$(cat /sys/devices/system/cpu/cpu0/cpufreq/scaling_governor 2>/dev/null || echo n/d)"
EPP="$(cat /sys/devices/system/cpu/cpu0/cpufreq/energy_performance_preference 2>/dev/null || echo n/d)"
echo "- **Governor / EPP:** \`${GOV}\` / \`${EPP}\`"
if compgen -G "/sys/class/thermal/thermal_zone*/temp" >/dev/null; then
  MAX_TEMP="$(cat /sys/class/thermal/thermal_zone*/temp 2>/dev/null | awk '{m=$1/1000; if(m>mx)mx=m} END{if(mx>0) printf "%.1f°C", mx; else print "n/d"}')"
  echo "- **Temp max:** \`${MAX_TEMP}\`"
fi
if command -v lscpu >/dev/null 2>&1; then
  P_CORES="$(lscpu -e=MAXMHZ 2>/dev/null | tail -n +2 | awk '{gsub(",", ".", $1); if($1+0 > max) max=$1+0; vals[NR]=$1+0} END{for(i=1;i<=NR;i++) if(vals[i]>=max-100) p++; else e++; printf "%d alto(s) / %d baixo(s) (max %.0f MHz)", p+0, e+0, max}')"
  echo "- **Topologia:** ${P_CORES}"
fi

echo ""
echo "### Processos mais pesados"
echo '```'
if ps -eo pid,pcpu,pmem,comm --sort=-pcpu >/dev/null 2>&1; then
  ps -eo pid,pcpu,pmem,comm --sort=-pcpu | awk 'NR<=6'
else
  ps -eo pid,pcpu,pmem,comm -r | awk 'NR<=6'
fi
echo '```'

if [[ -r "${VM_TOML}" ]]; then
  echo ""
  echo "### Config da VM (\`${VM_NAME}\`)"
  echo '```toml'
  grep -E '^(cpus|memory_mib|disk_format|graphics|resolution|refresh_rate|cpu_model|disk_controller)[[:space:]]*=' "${VM_TOML}" || true
  echo '```'
fi
