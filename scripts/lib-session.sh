#!/usr/bin/env bash
# Funcoes compartilhadas de sessao Wayland/GPU (Sway primario, fallback labwc).

reims_setup_session_env() {
  export PATH="${HOME}/reims-ctl/bin:${HOME}/.cargo/bin:${PATH}"
  export XCURSOR_SIZE="${XCURSOR_SIZE:-24}"
  export XCURSOR_THEME="${XCURSOR_THEME:-default}"
  # Permite Sway em NVIDIA (sem barra swaynag) e fallback software se necessario
  export WLR_RENDERER_ALLOW_SOFTWARE="${WLR_RENDERER_ALLOW_SOFTWARE:-1}"
  export SWAY_UNSUPPORTED_GPU="${SWAY_UNSUPPORTED_GPU:-true}"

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

  # Carrega layout de teclado do sistema (ABNT2 etc.) para o Sway/libxkbcommon
  if [[ -z "${XKB_DEFAULT_LAYOUT:-}" ]]; then
    if [[ -r /etc/X11/xorg.conf.d/00-keyboard.conf ]]; then
      local lay mod var opt
      lay="$(sed -n 's/^[[:space:]]*Option[[:space:]]*"XkbLayout"[[:space:]]*"\([^"]*\)".*/\1/p' /etc/X11/xorg.conf.d/00-keyboard.conf | tail -n 1 || true)"
      mod="$(sed -n 's/^[[:space:]]*Option[[:space:]]*"XkbModel"[[:space:]]*"\([^"]*\)".*/\1/p' /etc/X11/xorg.conf.d/00-keyboard.conf | tail -n 1 || true)"
      var="$(sed -n 's/^[[:space:]]*Option[[:space:]]*"XkbVariant"[[:space:]]*"\([^"]*\)".*/\1/p' /etc/X11/xorg.conf.d/00-keyboard.conf | tail -n 1 || true)"
      opt="$(sed -n 's/^[[:space:]]*Option[[:space:]]*"XkbOptions"[[:space:]]*"\([^"]*\)".*/\1/p' /etc/X11/xorg.conf.d/00-keyboard.conf | tail -n 1 || true)"
      if [[ -n "${lay}" ]]; then export XKB_DEFAULT_LAYOUT="${lay}"; fi
      if [[ -n "${mod}" ]]; then export XKB_DEFAULT_MODEL="${mod}"; fi
      if [[ -n "${var}" ]]; then export XKB_DEFAULT_VARIANT="${var}"; fi
      if [[ -n "${opt}" ]]; then export XKB_DEFAULT_OPTIONS="${opt}"; fi
    elif [[ -r /etc/default/keyboard ]]; then
      local k_lay k_mod k_var k_opt
      k_lay="$(sed -n 's/^XKBLAYOUT="\?\([^"]*\)"\?/\1/p' /etc/default/keyboard | tail -n 1 || true)"
      k_mod="$(sed -n 's/^XKBMODEL="\?\([^"]*\)"\?/\1/p' /etc/default/keyboard | tail -n 1 || true)"
      k_var="$(sed -n 's/^XKBVARIANT="\?\([^"]*\)"\?/\1/p' /etc/default/keyboard | tail -n 1 || true)"
      k_opt="$(sed -n 's/^XKBOPTIONS="\?\([^"]*\)"\?/\1/p' /etc/default/keyboard | tail -n 1 || true)"
      if [[ -n "${k_lay}" ]]; then export XKB_DEFAULT_LAYOUT="${k_lay}"; fi
      if [[ -n "${k_mod}" ]]; then export XKB_DEFAULT_MODEL="${k_mod}"; fi
      if [[ -n "${k_var}" ]]; then export XKB_DEFAULT_VARIANT="${k_var}"; fi
      if [[ -n "${k_opt}" ]]; then export XKB_DEFAULT_OPTIONS="${k_opt}"; fi
    fi
  fi
  return 0
}

reims_find_sway_sock() {
  if [[ -n "${SWAYSOCK:-}" && -S "${SWAYSOCK}" ]]; then
    echo "${SWAYSOCK}"
    return 0
  fi
  local uid_num
  uid_num="$(id -u)"
  if [[ -d "/run/user/${uid_num}" ]]; then
    local s
    for s in "/run/user/${uid_num}"/sway-ipc.*.sock; do
      if [[ -S "${s}" ]]; then
        echo "${s}"
        return 0
      fi
    done
  fi
  return 1
}

reims_has_nvidia() {
  [[ -d /proc/driver/nvidia ]] && return 0
  command -v lspci >/dev/null 2>&1 && lspci 2>/dev/null | grep -qi 'nvidia' && return 0
  return 1
}

reims_setup_gpu_cache_env() {
  # Cache persistente de shaders Vulkan/OpenGL para reduzir micro-travamentos em animacoes e apps
  export MESA_SHADER_CACHE_MAX_SIZE="${MESA_SHADER_CACHE_MAX_SIZE:-2G}"
  export __GL_SHADER_DISK_CACHE="${__GL_SHADER_DISK_CACHE:-1}"
  export __GL_SHADER_DISK_CACHE_SIZE="${__GL_SHADER_DISK_CACHE_SIZE:-2147483648}"
  export __GL_SHADER_DISK_CACHE_SKIP_CLEANUP="${__GL_SHADER_DISK_CACHE_SKIP_CLEANUP:-1}"
}

reims_maybe_prefer_wayland_sdl() {
  # SDL 3.4.22 cai para XWayland quando o compositor nao anuncia fifo-v1 (ex.: Sway 1.10),
  # bloqueando gestos Wayland zwp_pointer_gestures_v1. Forca Wayland nativo em GPU unica
  # (respeitando override explicito do usuario e deixando multi-GPU NVIDIA ao winsys.rs).
  if [[ -n "${SDL_VIDEO_DRIVER:-}" || -z "${WAYLAND_DISPLAY:-}" ]]; then
    return 0
  fi
  local n_cards=0
  local c
  for c in /sys/class/drm/card[0-9]*; do
    if [[ -d "${c}" && "${c}" != *-* ]]; then
      n_cards=$((n_cards + 1))
    fi
  done
  if [[ "${n_cards}" -ge 2 ]]; then
    if (declare -F reims_has_nvidia >/dev/null 2>&1 && reims_has_nvidia) || [[ -d /proc/driver/nvidia ]]; then
      return 0
    fi
  fi
  export SDL_VIDEO_DRIVER="wayland"
  return 0
}

reims_prepare_display_rc() {
  local script_dir="$1"
  if [[ -x "${script_dir}/configure-display.sh" ]]; then
    "${script_dir}/configure-display.sh" --write-rc || true
  fi
}

reims_session_log_file() {
  local lib_dir
  lib_dir="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
  if [[ -f "${lib_dir}/lib-paths.sh" ]]; then
    # shellcheck source=scripts/lib-paths.sh
    source "${lib_dir}/lib-paths.sh"
    reims_init_paths
  fi
  local state_dir="${REIMS_STATE_DIR:-${HOME}/.local/state/reims-box}"
  mkdir -p "${state_dir}"
  echo "${state_dir}/last-session.log"
}
