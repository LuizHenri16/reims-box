#!/usr/bin/env bash
set -euo pipefail

# Executado uma unica vez no primeiro boot do Debian 13 instalado via ISO Reims-Book.
# Roda /home/reims/reims-book/install.sh com sudo temporario e depois se desabilita.

MARKER="/var/lib/reims-book-firstboot.done"
LOG="/var/log/reims-book-firstboot.log"
SUDOERS_TMP="/etc/sudoers.d/99-reims-firstboot"
TARGET_USER="reims"
PROJECT_DIR="/home/${TARGET_USER}/reims-book"

if [[ -f "${MARKER}" ]]; then
  exit 0
fi

exec > >(tee -a "${LOG}") 2>&1
echo "=== [ReimsBox First Boot] $(date) ==="

cleanup() {
  rm -f "${SUDOERS_TMP}"
}
trap cleanup EXIT

# Aguarda ate 60s por conectividade de rede (cabo/Wi-Fi)
echo "Aguardando rede..."
NET_OK=0
for _ in $(seq 1 30); do
  if getent hosts deb.debian.org >/dev/null 2>&1; then
    NET_OK=1
    break
  fi
  sleep 2
done

if [[ "${NET_OK}" -ne 1 ]]; then
  echo "AVISO: Sem acesso a deb.debian.org no primeiro boot."
  echo "Conecte na internet (cabo ou Wi-Fi) e rode manualmente:"
  echo "  cd ${PROJECT_DIR} && ./install.sh"
  exit 1
fi

# Libera sudo temporariamente apenas para rodar o install.sh como usuario comum
echo "${TARGET_USER} ALL=(ALL) NOPASSWD:ALL" > "${SUDOERS_TMP}"
chmod 0440 "${SUDOERS_TMP}"

su - "${TARGET_USER}" -c "cd '${PROJECT_DIR}' && ./install.sh"
su - "${TARGET_USER}" -c "cd '${PROJECT_DIR}' && ./scripts/enable-autostart.sh --cli-on" || true
# Configura o primeiro boot normal para abrir direto o Painel Visual (fullscreen)
su - "${TARGET_USER}" -c "mkdir -p ~/.config/reims-book && echo panel > ~/.config/reims-book/boot-mode" || true

touch "${MARKER}"
systemctl disable reims-firstboot.service >/dev/null 2>&1 || true

echo ""
echo "================================================================"
echo " [ReimsBox First Boot] Concluido com sucesso!"
echo "================================================================"
echo " No proximo boot, o Painel Visual (reimsbox-panel) abre direto."
echo " Recomenda-se trocar a senha padrao com: passwd"
echo " Reinicie com: sudo reboot"
