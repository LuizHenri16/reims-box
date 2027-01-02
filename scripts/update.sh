#!/usr/bin/env bash
set -euo pipefail

# Atualiza o ReimsBox a partir do GitHub (com ponto de rollback automatico) e/ou o motor reims-ctl.
# Uso:
#   ./scripts/update.sh                         # atualiza scripts + painel web (salva ponto de rollback)
#   ./scripts/update.sh --rollback              # volta para o commit anterior salvo antes do ultimo update
#   ./scripts/update.sh --reims                 # atualiza tambem o reims-ctl (modo auto)
#   ./scripts/update.sh --reims-mode stable     # pre-compilado estavel (weekly) via get.sh/reims-ctl update
#   ./scripts/update.sh --reims-mode nightly    # pre-compilado nightly via get.sh/reims-ctl update
#   ./scripts/update.sh --reims-mode source     # compila direto no host (~/.local/src/reims-vgpu)
#   ./scripts/update.sh --reims-only --reims-mode nightly  # atualiza somente o reims-ctl

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
PROJECT_DIR="$(cd "${SCRIPT_DIR}/.." && pwd)"
# shellcheck source=scripts/lib-sudo.sh
source "${SCRIPT_DIR}/lib-sudo.sh"
# shellcheck source=scripts/lib-paths.sh
source "${SCRIPT_DIR}/lib-paths.sh"

reims_require_non_root
reims_init_paths

REPO_URL="https://github.com/LuizHenri16/reims-box.git"
REIMS_REPO="https://github.com/steelbrain/reims-vgpu.git"
REIMS_SRC="${HOME}/.local/src/reims-vgpu"
REIMS_PREBUILT_DIR="${HOME}/reims-ctl"
REIMS_GET_URL="https://raw.githubusercontent.com/steelbrain/reims-vgpu/master/scripts/get.sh"
ROLLBACK_FILE="${REIMS_STATE_DIR}/rollback.json"
UPDATE_REIMS=0
REIMS_MODE="auto"
REIMS_ONLY=0
DO_ROLLBACK=0

while [[ $# -gt 0 ]]; do
  case "$1" in
    --rollback) DO_ROLLBACK=1; shift ;;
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
      echo "Uso: ./scripts/update.sh [--rollback] [--reims] [--reims-only] [--reims-mode auto|stable|nightly|source]"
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

compile_all_python() {
  python3 -m py_compile \
    "${PROJECT_DIR}/panel/"*.py \
    "${PROJECT_DIR}/scripts/reimsbox-cli.py" \
    "${PROJECT_DIR}/scripts/panel-kiosk.py"
}

restart_panel_if_needed() {
  if [[ "${REIMS_PANEL_SELF_UPDATE:-0}" -eq 1 ]]; then
    echo "==> Reinicio automatico sera feito pelo proprio servico do painel."
  elif [[ -f /etc/systemd/system/reims-panel.service ]]; then
    echo "==> Reiniciando painel web (reims-panel)..."
    reims_sudo systemctl restart reims-panel
  else
    echo "==> Servico reims-panel nao encontrado; pulando restart."
  fi
}

if [[ "${DO_ROLLBACK}" -eq 1 ]]; then
  if [[ ! -d "${PROJECT_DIR}/.git" ]]; then
    echo "Erro: ${PROJECT_DIR} nao e um repositorio Git; rollback indisponivel."
    exit 1
  fi
  if [[ ! -f "${ROLLBACK_FILE}" ]]; then
    echo "Erro: nenhum ponto de rollback salvo em ${ROLLBACK_FILE}."
    exit 1
  fi
  TARGET_SHA="$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1],encoding="utf-8")).get("commit",""))' "${ROLLBACK_FILE}" 2>/dev/null || true)"
  if [[ -z "${TARGET_SHA}" ]] || ! git -C "${PROJECT_DIR}" cat-file -e "${TARGET_SHA}^{commit}" 2>/dev/null; then
    echo "Erro: commit de rollback '${TARGET_SHA}' nao encontrado localmente."
    exit 1
  fi
  echo "==> Revertendo ReimsBox para versao anterior (${TARGET_SHA:0:7})..."
  git -C "${PROJECT_DIR}" reset --hard "${TARGET_SHA}"
  rm -f "${ROLLBACK_FILE}"
  chmod +x "${PROJECT_DIR}/install.sh" "${PROJECT_DIR}/scripts/"*.sh
  echo "==> Validando sintaxe Python..."
  compile_all_python
  restart_panel_if_needed
  echo ""
  echo "Rollback concluido com sucesso!"
  git -C "${PROJECT_DIR}" log -1 --oneline --decorate
  exit 0
fi

activate_reims_binary() {
  local mode="$1"
  local prebuilt_bin="${REIMS_PREBUILT_DIR}/bin/reims-ctl"
  local cargo_bin="${HOME}/.cargo/bin/reims-ctl"

  case "${mode}" in
    stable|nightly)
      if [[ -x "${prebuilt_bin}" && -d "${HOME}/.cargo/bin" ]]; then
        if [[ -e "${cargo_bin}" && ! -L "${cargo_bin}" ]]; then
          local bak="${cargo_bin}.source.bak"
          mv -f "${cargo_bin}" "${bak}"
          echo " -> Backup do binario source antigo salvo em ${bak}"
        fi
        ln -sf "${prebuilt_bin}" "${cargo_bin}"
        echo " -> Ativado pre-compilado (${mode}) em ${cargo_bin} -> ${prebuilt_bin}"
      fi
      ;;
    source)
      if [[ -L "${cargo_bin}" ]]; then
        rm -f "${cargo_bin}"
      fi
      ;;
  esac
}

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
      activate_reims_binary "${mode}"
      ;;
    source)
      echo "==> Compilando reims-ctl direto no host (${REIMS_SRC})..."
      if [[ -d "${REIMS_SRC}/.git" ]]; then
        git -C "${REIMS_SRC}" fetch origin master --tags
        git -C "${REIMS_SRC}" checkout master 2>/dev/null || true
        git -C "${REIMS_SRC}" pull --ff-only origin master
      else
        mkdir -p "$(dirname "${REIMS_SRC}")"
        git clone --depth 1 "${REIMS_REPO}" "${REIMS_SRC}"
      fi
      activate_reims_binary "source"
      if [[ -x "${REIMS_SRC}/scripts/install-ctl.sh" ]]; then
        (cd "${REIMS_SRC}" && ./scripts/install-ctl.sh --yes --update)
      else
        echo "Erro: scripts/install-ctl.sh nao encontrado em ${REIMS_SRC}."
        exit 1
      fi
      ;;
  esac

  local active_bin
  active_bin="$(command -v reims-ctl 2>/dev/null || true)"
  if [[ -n "${active_bin}" ]]; then
    echo " -> Binario ativo: ${active_bin}"
    "${active_bin}" --version || true
  fi
}

if [[ "${REIMS_ONLY}" -eq 1 ]]; then
  update_reims_ctl "${REIMS_MODE}"
  echo ""
  echo "Motor reims-ctl atualizado (modo: ${REIMS_MODE})!"
  exit 0
fi

echo "==> [1/4] Atualizando repositorio ReimsBox..."
if [[ -d "${PROJECT_DIR}/.git" ]]; then
  PREV_FULL="$(git -C "${PROJECT_DIR}" rev-parse HEAD 2>/dev/null || true)"
  PREV_SHORT="$(git -C "${PROJECT_DIR}" rev-parse --short HEAD 2>/dev/null || true)"
  PREV_SUBJ="$(git -C "${PROJECT_DIR}" log -1 --format=%s 2>/dev/null || true)"
  git -C "${PROJECT_DIR}" config core.fileMode false
  git -C "${PROJECT_DIR}" fetch --all --tags
  # Garante estar na branch main caso tenha vindo de um rollback (detached HEAD)
  if ! git -C "${PROJECT_DIR}" symbolic-ref -q HEAD >/dev/null 2>&1; then
    git -C "${PROJECT_DIR}" checkout -B main origin/main
  else
    git -C "${PROJECT_DIR}" pull --ff-only
  fi
  NEW_FULL="$(git -C "${PROJECT_DIR}" rev-parse HEAD 2>/dev/null || true)"
  if [[ -n "${PREV_FULL}" && -n "${NEW_FULL}" && "${PREV_FULL}" != "${NEW_FULL}" ]]; then
    python3 - "${ROLLBACK_FILE}" "${PREV_FULL}" "${PREV_SHORT}" "${PREV_SUBJ}" <<'PY'
import json, sys, time
from pathlib import Path
p = Path(sys.argv[1])
p.parent.mkdir(parents=True, exist_ok=True)
p.write_text(json.dumps({
    "commit": sys.argv[2],
    "short": sys.argv[3],
    "subject": sys.argv[4],
    "saved_at": int(time.time()),
}, ensure_ascii=False, indent=2), encoding="utf-8")
PY
    echo " -> Ponto de rollback salvo: ${PREV_SHORT} (${PREV_SUBJ})"
  fi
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
compile_all_python

if [[ "${REIMS_PANEL_SELF_UPDATE:-0}" -ne 1 && ! -x /usr/local/bin/reimsbox-panel && -f "${PROJECT_DIR}/scripts/launch-panel.sh" ]]; then
  echo " -> Criando atalho global /usr/local/bin/reimsbox-panel..."
  reims_sudo_write 0755 /usr/local/bin/reimsbox-panel <<EOF
#!/usr/bin/env bash
exec bash "${PROJECT_DIR}/scripts/launch-panel.sh" "\$@"
EOF
fi

echo "==> [3/4] Aplicando atualizacao no servico do painel..."
restart_panel_if_needed

if [[ "${UPDATE_REIMS}" -eq 1 ]]; then
  echo "==> [4/4] Atualizando reims-ctl (modo: ${REIMS_MODE})..."
  update_reims_ctl "${REIMS_MODE}"
else
  echo "==> [4/4] reims-ctl mantido na versao atual (use --reims ou --reims-mode para atualizar tambem)."
fi

echo ""
echo "ReimsBox atualizado com sucesso!"
git -C "${PROJECT_DIR}" log -1 --oneline --decorate
