#!/usr/bin/env bash
set -euo pipefail

# Atualiza o ReimsBox a partir do GitHub (e opcionalmente o reims-ctl).
# Uso:
#   ./scripts/update.sh           # atualiza scripts + painel web
#   ./scripts/update.sh --reims   # atualiza tambem o reims-ctl (steelbrain/reims-vgpu)

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

PROJECT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
REPO_URL="https://github.com/LuizHenri16/reims-box.git"
REIMS_SRC="${HOME}/.local/src/reims-vgpu"
UPDATE_REIMS=0

for arg in "$@"; do
  case "${arg}" in
    --reims) UPDATE_REIMS=1 ;;
    -h|--help)
      echo "Uso: ./scripts/update.sh [--reims]"
      exit 0
      ;;
    *)
      echo "Opcao desconhecida: ${arg}"
      exit 1
      ;;
  esac
done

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
  echo "==> [4/4] Atualizando reims-ctl (steelbrain/reims-vgpu)..."
  if [[ -d "${REIMS_SRC}/.git" ]]; then
    git -C "${REIMS_SRC}" pull --ff-only
    if [[ -x "${REIMS_SRC}/scripts/install-ctl.sh" ]]; then
      (cd "${REIMS_SRC}" && ./scripts/install-ctl.sh --yes)
    fi
  else
    echo "AVISO: ${REIMS_SRC} nao encontrado."
  fi
else
  echo "==> [4/4] reims-ctl mantido na versao atual (use --reims para atualizar tambem)."
fi

echo ""
echo "ReimsBox atualizado com sucesso!"
git -C "${PROJECT_DIR}" log -1 --oneline --decorate
