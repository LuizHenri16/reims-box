#!/usr/bin/env bash
set -euo pipefail

# Controla o desligamento/religamento da tela fisica pelo swayidle sem apagar
# a tela enquanto houver audio/midia tocando na VM macOS ou no host (issue #46).
#
# Uso:
#   ./scripts/screen-sleep-action.sh off        # idle timeout (respeita midia ativa e inibidor)
#   ./scripts/screen-sleep-action.sh force-off  # before-sleep (suspensao real do host)
#   ./scripts/screen-sleep-action.sh on         # resume / after-resume (no-op se nao dormiu)

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
if [[ -f "${SCRIPT_DIR}/lib-paths.sh" ]]; then
  # shellcheck source=scripts/lib-paths.sh
  source "${SCRIPT_DIR}/lib-paths.sh"
  reims_init_paths
fi
if [[ -f "${SCRIPT_DIR}/lib-session.sh" ]]; then
  # shellcheck source=scripts/lib-session.sh
  source "${SCRIPT_DIR}/lib-session.sh"
fi

ACTION="${1:-}"
STATE_DIR="${REIMS_STATE_DIR:-${HOME}/.local/state/reims-box}"
SLEEP_FLAG="${REIMS_SLEEP_FLAG:-${STATE_DIR}/screen-sleeping}"
INHIBIT_FLAG="${REIMS_INHIBIT_FLAG:-${STATE_DIR}/inhibit-screen-sleep}"
DISPLAY_SCRIPT="${REIMS_DISPLAY_SCRIPT:-${SCRIPT_DIR}/configure-display.sh}"
ALSA_DIR="${REIMS_ALSA_DIR:-/proc/asound}"
mkdir -p "${STATE_DIR}"

has_active_audio() {
  # 1. PipeWire / PulseAudio (LC_ALL=C evita quebra em pt_BR.UTF-8)
  if command -v pactl >/dev/null 2>&1; then
    if LC_ALL=C LANG=C pactl list sink-inputs 2>/dev/null | grep -qiE '^[[:space:]]*Corked:[[:space:]]*no\b'; then
      return 0
    fi
  fi
  # 2. Fallback direto no ALSA (streams de reproducao PCM em estado RUNNING)
  local st
  for st in "${ALSA_DIR}"/card*/pcm*p/sub*/status; do
    [[ -r "${st}" ]] || continue
    if grep -q '^state: RUNNING' "${st}" 2>/dev/null; then
      return 0
    fi
  done
  return 1
}

power_off_outputs() {
  touch "${SLEEP_FLAG}"
  if command -v swaymsg >/dev/null 2>&1; then
    local sock="${SWAYSOCK:-}"
    if [[ -z "${sock}" ]] && declare -F reims_find_sway_sock >/dev/null 2>&1; then
      sock="$(reims_find_sway_sock 2>/dev/null || true)"
    fi
    if [[ -n "${sock}" && -S "${sock}" ]]; then
      SWAYSOCK="${sock}" swaymsg 'output * power off' >/dev/null 2>&1 \
        || SWAYSOCK="${sock}" swaymsg 'output * dpms off' >/dev/null 2>&1 \
        || true
      return 0
    fi
  fi
  if command -v wlopm >/dev/null 2>&1; then
    wlopm --off '*' >/dev/null 2>&1 || true
    return 0
  fi
  return 0
}

power_on_outputs() {
  local did_wake=0
  if command -v swaymsg >/dev/null 2>&1; then
    local sock="${SWAYSOCK:-}"
    if [[ -z "${sock}" ]] && declare -F reims_find_sway_sock >/dev/null 2>&1; then
      sock="$(reims_find_sway_sock 2>/dev/null || true)"
    fi
    if [[ -n "${sock}" && -S "${sock}" ]]; then
      SWAYSOCK="${sock}" swaymsg 'output * power on' >/dev/null 2>&1 \
        || SWAYSOCK="${sock}" swaymsg 'output * dpms on' >/dev/null 2>&1 \
        || true
      did_wake=1
    fi
  fi
  if [[ "${did_wake}" -eq 0 ]] && command -v wlopm >/dev/null 2>&1; then
    wlopm --on '*' >/dev/null 2>&1 || true
  fi
  if [[ -x "${DISPLAY_SCRIPT}" ]]; then
    sleep "${REIMS_WAKE_DELAY:-1}"
    bash "${DISPLAY_SCRIPT}" --apply-hz >/dev/null 2>&1 || true
  fi
}

case "${ACTION}" in
  off)
    if [[ -f "${INHIBIT_FLAG}" ]]; then
      echo "==> screen-sleep ignorado: inibidor ativo (${INHIBIT_FLAG})"
      exit 0
    fi
    if has_active_audio; then
      echo "==> screen-sleep ignorado: audio/midia tocando na VM ou host"
      exit 0
    fi
    echo "==> screen-sleep: desligando tela fisica por inatividade"
    power_off_outputs
    ;;
  force-off)
    echo "==> screen-sleep: desligando tela fisica (suspensao do host)"
    power_off_outputs
    ;;
  on)
    # No-op se a tela nunca foi desligada (evita flicker/reapply de Hz apos video)
    if [[ ! -f "${SLEEP_FLAG}" ]]; then
      exit 0
    fi
    rm -f "${SLEEP_FLAG}"
    echo "==> screen-sleep: religando tela fisica"
    power_on_outputs
    ;;
  *)
    echo "Uso: $0 {off|force-off|on}" >&2
    exit 1
    ;;
esac
