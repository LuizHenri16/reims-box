#!/usr/bin/env bash
# Padronizacao de caminhos reims-box com migracao/fallback transparente de reims-book (#6).

reims_migrate_user_dir() {
  local new_dir="$1"
  local old_dir="$2"

  if [[ -L "${old_dir}" ]]; then
    mkdir -p "${new_dir}"
    return 0
  fi

  if [[ ! -e "${new_dir}" && -d "${old_dir}" ]]; then
    mkdir -p "${new_dir}"
    cp -a "${old_dir}/." "${new_dir}/" 2>/dev/null || true
    local bak_dir="${old_dir}.migrated-$$"
    if mv "${old_dir}" "${bak_dir}" 2>/dev/null; then
      if ln -s "${new_dir}" "${old_dir}" 2>/dev/null; then
        rm -rf "${bak_dir}" 2>/dev/null || true
      else
        mv "${bak_dir}" "${old_dir}" 2>/dev/null || true
      fi
    fi
  else
    mkdir -p "${new_dir}"
  fi
}

reims_init_paths() {
  local home_dir="${HOME:-/root}"
  REIMS_CFG_DIR="${home_dir}/.config/reims-box"
  REIMS_LEGACY_CFG_DIR="${home_dir}/.config/reims-book"
  REIMS_STATE_DIR="${home_dir}/.local/state/reims-box"
  REIMS_LEGACY_STATE_DIR="${home_dir}/.local/state/reims-book"

  reims_migrate_user_dir "${REIMS_CFG_DIR}" "${REIMS_LEGACY_CFG_DIR}"
  reims_migrate_user_dir "${REIMS_STATE_DIR}" "${REIMS_LEGACY_STATE_DIR}"

  export REIMS_CFG_DIR REIMS_STATE_DIR
}

reims_cfg_file() {
  # Retorna caminho em ~/.config/reims-box/<name>, copiando do legado se existir apenas la
  local rel="$1"
  [[ -z "${REIMS_CFG_DIR:-}" ]] && reims_init_paths
  local new_f="${REIMS_CFG_DIR}/${rel}"
  local old_f="${REIMS_LEGACY_CFG_DIR}/${rel}"
  if [[ ! -e "${new_f}" && -e "${old_f}" ]]; then
    mkdir -p "$(dirname "${new_f}")"
    cp -a "${old_f}" "${new_f}" 2>/dev/null || echo "${old_f}"
  fi
  echo "${new_f}"
}
