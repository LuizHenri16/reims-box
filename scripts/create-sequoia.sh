#!/usr/bin/env bash
set -euo pipefail

# Cria a VM macOS Sequoia usando reims-ctl (baixa os arquivos direto da Apple).
# Uso: ./scripts/create-sequoia.sh [--name mac] [--macos sequoia|tahoe] [--cpus N] [--memory 10G] [--disk-size 80G] [--start]

export PATH="${HOME}/.cargo/bin:${PATH}"

VM_NAME="mac"
MACOS_VERSION="sequoia"
CPUS=""
MEMORY=""
DISK_SIZE=""
START_FLAG=""

while [[ $# -gt 0 ]]; do
  case "$1" in
    --name)
      VM_NAME="${2:-mac}"
      shift 2
      ;;
    --macos)
      MACOS_VERSION="${2:-sequoia}"
      shift 2
      ;;
    --cpus)
      CPUS="${2:-}"
      shift 2
      ;;
    --memory)
      MEMORY="${2:-}"
      shift 2
      ;;
    --disk-size)
      DISK_SIZE="${2:-}"
      shift 2
      ;;
    --start)
      START_FLAG="--start"
      shift
      ;;
    -h|--help)
      echo "Uso: ./scripts/create-sequoia.sh [--name mac] [--macos sequoia|tahoe] [--cpus N] [--memory 10G] [--disk-size 80G] [--start]"
      exit 0
      ;;
    *)
      echo "Opcao desconhecida: $1"
      exit 1
      ;;
  esac
done

if ! command -v reims-ctl >/dev/null 2>&1; then
  echo "Erro: reims-ctl nao encontrado no PATH. Execute ./install.sh primeiro."
  exit 1
fi

echo "==> Rodando diagnostico rapido (reims-ctl doctor)..."
reims-ctl doctor || {
  echo ""
  echo "AVISO: reims-ctl doctor retornou erro ou pendencia acima."
  read -r -p "Deseja continuar mesmo assim? [s/N] " REPLY
  if [[ ! "${REPLY}" =~ ^[sSyY]$ ]]; then
    exit 1
  fi
}

CMD=(reims-ctl create "${VM_NAME}" --macos "${MACOS_VERSION}")
[[ -n "${CPUS}" ]] && CMD+=(--cpus "${CPUS}")
[[ -n "${MEMORY}" ]] && CMD+=(--memory "${MEMORY}")
[[ -n "${DISK_SIZE}" ]] && CMD+=(--disk-size "${DISK_SIZE}")
[[ -n "${START_FLAG}" ]] && CMD+=("${START_FLAG}")

echo "==> Criando VM: ${CMD[*]}"
exec "${CMD[@]}"
