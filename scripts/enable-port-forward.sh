#!/usr/bin/env bash
set -euo pipefail

# Habilita mDNS (.local via avahi-daemon) para que o host mantenha sempre o mesmo
# endereco (<hostname>.local) mesmo quando o IP muda por DHCP, e configura
# GatewayPorts clientspecified no sshd para encaminhar portas da VM (ex.: Deskflow 24800).
#
# Uso: ./scripts/enable-port-forward.sh

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

SHORT_HOST="$(hostname -s 2>/dev/null || hostname)"

echo "==> [1/2] Habilitando mDNS (${SHORT_HOST}.local) via avahi-daemon..."
if systemctl list-unit-files 2>/dev/null | grep -q '^avahi-daemon\.service'; then
  sudo systemctl enable --now avahi-daemon >/dev/null 2>&1 || true
  echo "    -> Endereco fixo na LAN: ${SHORT_HOST}.local"
else
  echo "    AVISO: avahi-daemon nao instalado (instale: sudo apt-get install -y avahi-daemon libnss-mdns)."
fi

echo "==> [2/2] Liberando encaminhamento TCP (GatewayPorts clientspecified) no sshd..."
if [[ -d /etc/ssh/sshd_config.d ]]; then
  if ! sudo -n true >/dev/null 2>&1; then
    sudo -v
  fi
  sudo tee /etc/ssh/sshd_config.d/99-reimsbox-forward.conf >/dev/null <<'EOF'
# ReimsBox: permite tunel reverso SSH da VM macOS (ex.: Deskflow 24800, LocalSend 53317)
AllowTcpForwarding yes
GatewayPorts clientspecified
EOF
  if sudo sshd -t 2>/dev/null; then
    sudo systemctl reload ssh 2>/dev/null || sudo systemctl reload sshd 2>/dev/null || true
    echo "    -> sshd recarregado com sucesso."
  else
    echo "    AVISO: validacao 'sshd -t' falhou; removendo 99-reimsbox-forward.conf."
    sudo rm -f /etc/ssh/sshd_config.d/99-reimsbox-forward.conf
  fi
fi

echo ""
echo "================================================================"
echo " Pronto!"
echo " - Painel web:       http://${SHORT_HOST}.local:8088"
echo " - SSH:              ssh ${USER}@${SHORT_HOST}.local"
echo " - Deskflow Bridge:  ${SHORT_HOST}.local:24800"
echo "================================================================"
