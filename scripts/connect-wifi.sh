#!/usr/bin/env bash
set -euo pipefail

# Atalho simples para conectar no Wi-Fi via NetworkManager no Debian 13.
# Uso: ./scripts/connect-wifi.sh "NOME_DA_REDE" "SENHA"

SSID="${1:-}"
PASS="${2:-}"

if ! command -v nmcli >/dev/null 2>&1; then
  echo "Erro: nmcli nao encontrado. Execute ./install.sh primeiro."
  exit 1
fi

if [[ -z "${SSID}" ]]; then
  echo "==> Redes Wi-Fi disponiveis:"
  nmcli dev wifi list
  echo ""
  echo "Uso: ./scripts/connect-wifi.sh \"NOME_DA_REDE\" \"SENHA\""
  exit 0
fi

if [[ -z "${PASS}" ]]; then
  exec nmcli dev wifi connect "${SSID}"
fi

exec nmcli dev wifi connect "${SSID}" password "${PASS}"
