#!/usr/bin/env bash
# Helper compartilhado de privilegios (sudo) do ReimsBox.
# Evita chamadas sudo espalhadas sem tratamento de TTY e centraliza keepalive e escrita segura.

reims_require_non_root() {
  if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    echo "Erro: execute este script como usuario comum (nao root). Ele pedira sudo quando necessario." >&2
    exit 1
  fi
}

reims_has_sudo_nopasswd() {
  [[ "${EUID:-$(id -u)}" -eq 0 ]] && return 0
  sudo -n true >/dev/null 2>&1
}

reims_sudo() {
  if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    "$@"
  elif [[ -n "${SUDO_ASKPASS:-}" && -x "${SUDO_ASKPASS}" ]]; then
    sudo -A "$@"
  elif [[ ! -t 0 ]] && ! sudo -n true >/dev/null 2>&1; then
    sudo -n "$@"
  else
    sudo "$@"
  fi
}

reims_ensure_sudo() {
  if [[ "${EUID:-$(id -u)}" -eq 0 ]] || sudo -n true >/dev/null 2>&1; then
    return 0
  fi
  if [[ -n "${SUDO_ASKPASS:-}" && -x "${SUDO_ASKPASS}" ]]; then
    if sudo -A -v >/dev/null 2>&1; then
      return 0
    fi
    echo "ERRO: falha na autenticacao sudo via SUDO_ASKPASS." >&2
    return 1
  fi
  if [[ -t 0 ]]; then
    echo "==> Autenticacao sudo necessaria (solicitada uma unica vez):"
    sudo -v || {
      echo "Erro: falha na autenticacao sudo." >&2
      return 1
    }
    return 0
  fi
  echo "ERRO: sudo exige senha e esta execucao nao possui terminal interativo (TTY)." >&2
  echo "Rode no terminal/SSH do host: reimsbox repair" >&2
  return 1
}

reims_start_sudo_keepalive() {
  if [[ "${EUID:-$(id -u)}" -eq 0 ]]; then
    return 0
  fi
  (while true; do sleep 45; sudo -n true >/dev/null 2>&1 || exit 0; done) &
  REIMS_SUDO_KEEPALIVE_PID=$!
}

reims_stop_sudo_keepalive() {
  if [[ -n "${REIMS_SUDO_KEEPALIVE_PID:-}" ]]; then
    kill "${REIMS_SUDO_KEEPALIVE_PID}" >/dev/null 2>&1 || true
    REIMS_SUDO_KEEPALIVE_PID=""
  fi
}

reims_sudo_write() {
  # Uso: reims_sudo_write 0644 /etc/caminho/arquivo <<'EOF' ... EOF
  local mode="$1"
  local dest="$2"
  local tmp
  tmp="$(mktemp)"
  cat > "${tmp}"
  reims_sudo mkdir -p "$(dirname "${dest}")"
  reims_sudo install -m "${mode}" "${tmp}" "${dest}"
  rm -f "${tmp}"
}
