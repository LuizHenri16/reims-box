#!/usr/bin/env bash
set -euo pipefail

# Atualiza o ReimsBox a partir do GitHub e/ou o motor reims-ctl (steelbrain/reims-vgpu).
# Uso:
#   ./scripts/update.sh                         # atualiza scripts + painel web
#   ./scripts/update.sh --reims                 # atualiza tambem o reims-ctl (modo auto)
#   ./scripts/update.sh --reims-mode stable     # pre-compilado estavel (weekly) via get.sh/reims-ctl update
#   ./scripts/update.sh --reims-mode nightly    # pre-compilado nightly via get.sh/reims-ctl update
#   ./scripts/update.sh --reims-mode source     # compila direto no host (~/.local/src/reims-vgpu)
#   ./scripts/update.sh --reims-only --reims-mode nightly  # atualiza somente o reims-ctl (sem reiniciar painel)

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_URL="https://github.com/LuizHenri16/reims-box.git"
REIMS_REPO="https://github.com/steelbrain/reims-vgpu.git"
REIMS_SRC="${HOME}/.local/src/reims-vgpu"
REIMS_PREBUILT_DIR="${HOME}/reims-ctl"
REIMS_GET_URL="https://raw.githubusercontent.com/steelbrain/reims-vgpu/master/scripts/get.sh"
UPDATE_REIMS=0
REIMS_MODE="auto"
REIMS_ONLY=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --reims) UPDATE_REIMS=1; shift ;;
    --reims-only) UPDATE_REIMS=1; REIMS_ONLY=1; shift ;;
    --reims-mode)
      UPDATE_REIMS=1
      REIMS_MODE="${2:-}"
      shift 2
      ;;
    --reims-mode=*)
      UPDATE_REIMS=1
      REIMS_MODE="${1#*=}"
      shift
      ;;
    -h|--help)
      echo "Uso: ./scripts/update.sh [--reims] [--reims-only] [--reims-mode auto|stable|nightly|source]"
      exit 0
      ;;
    *)
      echo "Opcao desconhecida: $1"
      exit 1
      ;;
  esac
done

case "${REIMS_MODE}" in
  auto|stable|nightly|source) ;;
  *)
    echo "Erro: --reims-mode invalido '${REIMS_MODE}' (use auto, stable, nightly ou source)."
    exit 1
    ;;
esac

update_reims_ctl() {
  local mode="$1"
  if [[ "${mode}" == "auto" ]]; then
    if [[ -x "${REIMS_PREBUILT_DIR}/bin/reims-ctl" && -f "${REIMS_PREBUILT_DIR}/VERSION" ]]; then
      local cur_ch="stable"
      if [[ -f "${REIMS_PREBUILT_DIR}/update-channel" ]]; then
        cur_ch="$(tr -d ' \r\n' < "${REIMS_PREBUILT_DIR}/update-channel" 2>/dev/null || echo "stable")"
      fi
      [[ "${cur_ch}" == "nightly" ]] && mode="nightly" || mode="stable"
    elif [[ -d "${REIMS_SRC}/.git" ]]; then
      mode="source"
    else
      mode="stable"
    fi
  fi

  case "${mode}" in
    stable|nightly)
      echo "==> Atualizando reims-ctl (pre-compilado, canal: ${mode})..."
      if [[ -x "${REIMS_PREBUILT_DIR}/bin/reims-ctl" && -f "${REIMS_PREBUILT_DIR}/VERSION" ]]; then
        "${REIMS_PREBUILT_DIR}/bin/reims-ctl" update --channel "${mode}"
      else
        curl -fsSL "${REIMS_GET_URL}" | sh -s -- --channel "${mode}"
      fi
      ;;
    source)
      echo "==> Compilando reims-ctl direto no host (${REIMS_SRC})..."
      if [[ -d "${REIMS_SRC}/.git" ]]; then
        git -C "${REIMS_SRC}" fetch origin master --tags
        git -C "${REIMS_SRC}" pull --ff-only origin master
      else
        mkdir -p "$(dirname "${REIMS_SRC}")"
        git clone --depth 1 "${REIMS_REPO}" "${REIMS_SRC}"
      fi
      if [[ -x "${REIMS_SRC}/scripts/install-ctl.sh" ]]; then
        (cd "${REIMS_SRC}" && ./scripts/install-ctl.sh --yes --update)
      else
        echo "Erro: scripts/install-ctl.sh nao encontrado em ${REIMS_SRC}."
        exit 1
      fi
      ;;
  esac
}

if [[ "${REIMS_ONLY}" -eq 1 ]]; then
  update_reims_ctl "${REIMS_MODE}"
  echo ""
  echo "Motor reims-ctl atualizado (modo: ${REIMS_MODE})!"
  exit 0
fi

echo "==> [1/4] Atualizando repositorio ReimsBox..."
if [[ -d "${PROJECT_DIR}/.git" ]]; then
  # Evita conflito por causa de chmod +x nos scripts
  git -C "${PROJECT_DIR}" config core.fileMode false
  git -C "${PROJECT_DIR}" fetch --all --tags
  git -C "${PROJECT_DIR}" pull --ff-only
else
  echo " -> Pasta ${PROJECT_DIR} veio de uma ISO (sem .git). Inicializando clone Git automaticamente..."
  git -C "${PROJECT_DIR}" init -b main
  git -C "${PROJECT_DIR}" remote add origin "${REPO_URL}"
  git -C "${PROJECT_DIR}" config core.fileMode false
  git -C "${PROJECT_DIR}" fetch --tags origin main
  git -C "${PROJECT_DIR}" reset --hard origin/main
  git -C "${PROJECT_DIR}" branch --set-upstream-to=origin/main main >/dev/null 2>&1 || true
fi

chmod +x "${PROJECT_DIR}/install.sh" "${PROJECT_DIR}/scripts/"*.sh

echo "==> [2/4] Validando sintaxe Python..."
python3 -m py_compile "${PROJECT_DIR}/panel/app.py" "${PROJECT_DIR}/scripts/reimsbox-cli.py" "${PROJECT_DIR}/scripts/panel-kiosk.py"

if [[ "${REIMS_PANEL_SELF_UPDATE:-0}" -ne 1 && ! -x /usr/local/bin/reimsbox-panel && -f "${PROJECT_DIR}/scripts/launch-panel.sh" ]]; then
  echo " -> Criando atalho global /usr/local/bin/reimsbox-panel..."
  sudo tee /usr/local/bin/reimsbox-panel >/dev/null <<EOF
#!/usr/bin/env bash
exec bash "${PROJECT_DIR}/scripts/launch-panel.sh" "\$@"
EOF
  sudo chmod +x /usr/local/bin/reimsbox-panel
fi

if [[ "${REIMS_PANEL_SELF_UPDATE:-0}" -eq 1 ]]; then
  echo "==> [3/4] Atualizacao iniciada pelo painel; reinicio automatico sera feito pelo servico."
elif [[ -f /etc/systemd/system/reims-panel.service ]]; then
  echo "==> [3/4] Reiniciando painel web (reims-panel)..."
  sudo systemctl restart reims-panel
else
  echo "==> [3/4] Servico reims-panel nao encontrado; pulando restart."
fi

if [[ "${UPDATE_REIMS}" -eq 1 ]]; then
  echo "==> [4/4] Atualizando reims-ctl (modo: ${REIMS_MODE})..."
  update_reims_ctl "${REIMS_MODE}"
else
  echo "==> [4/4] reims-ctl mantido na versao atual (use --reims ou --reims-mode para atualizar tambem)."
fi

echo ""
echo "ReimsBox atualizado com sucesso!"
git -C "${PROJECT_DIR}" log -1 --oneline --decorate
