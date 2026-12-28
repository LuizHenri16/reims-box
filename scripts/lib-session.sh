#!/usr/bin/env bash
# Funcoes compartilhadas de sessao Wayland/GPU para launch-panel.sh e launch-vm.sh.

reims_setup_session_env() {
  export PATH="${HOME}/.cargo/bin:${PATH}"
  export XCURSOR_SIZE="${XCURSOR_SIZE:-24}"
  export XCURSOR_THEME="${XCURSOR_THEME:-default}"

  if [[ -z "${XDG_RUNTIME_DIR:-}" ]]; then
    local uid_num
    uid_num="$(id -u)"
    if [[ -d "/run/user/${uid_num}" ]]; then
      export XDG_RUNTIME_DIR="/run/user/${uid_num}"
    else
      export XDG_RUNTIME_DIR="/tmp/reims-xdg-${uid_num}"
      mkdir -p -m 700 "${XDG_RUNTIME_DIR}"
    fi
  fi
}

reims_setup_gpu_cache_env() {
  # Cache persistente de shaders Vulkan/OpenGL para reduzir micro-travamentos em animacoes e apps
  export MESA_SHADER_CACHE_MAX_SIZE="${MESA_SHADER_CACHE_MAX_SIZE:-2G}"
  export __GL_SHADER_DISK_CACHE="${__GL_SHADER_DISK_CACHE:-1}"
  export __GL_SHADER_DISK_CACHE_SIZE="${__GL_SHADER_DISK_CACHE_SIZE:-2147483648}"
  export __GL_SHADER_DISK_CACHE_SKIP_CLEANUP="${__GL_SHADER_DISK_CACHE_SKIP_CLEANUP:-1}"
}

reims_prepare_display_rc() {
  local script_dir="$1"
  if [[ -x "${script_dir}/configure-display.sh" ]]; then
    "${script_dir}/configure-display.sh" --write-rc || true
  fi
}

reims_session_log_file() {
  local state_dir="${HOME}/.local/state/reims-book"
  mkdir -p "${state_dir}"
  echo "${state_dir}/last-session.log"
}
