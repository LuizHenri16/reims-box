#!/usr/bin/env bash
set -uo pipefail

# Executado uma unica vez no primeiro boot do Debian 13 instalado via ISO ReimsBox.
# Usa checkpoints por etapa para evitar loops silenciosos caso algum passo falhe.

MARKER="/var/lib/reims-book-firstboot.done"
FAILED_MARKER="/var/lib/reims-book-firstboot.failed"
STAGE_DIR="/var/lib/reimsbox/stages"
LOG="/var/log/reims-book-firstboot.log"
SUDOERS_TMP="/etc/sudoers.d/99-reims-firstboot"
TARGET_USER="reims"
PROJECT_DIR="/home/${TARGET_USER}/reims-book"

if [[ -f "${MARKER}" ]]; then
  exit 0
fi

mkdir -p "${STAGE_DIR}"
exec > >(tee -a "${LOG}") 2>&1
echo "=== [ReimsBox First Boot] $(date) ==="

cleanup() {
  rm -f "${SUDOERS_TMP}"
}
trap cleanup EXIT

run_stage() {
  local name="$1"
  shift
  local flag="${STAGE_DIR}/${name}.done"
  if [[ -f "${flag}" ]]; then
    echo " -> Etapa '${name}' ja concluida, pulando."
    return 0
  fi
  echo "==> [First Boot] Executando etapa: ${name}..."
  if "$@"; then
    touch "${flag}"
    return 0
  else
    local rc=$?
    echo "ERRO: etapa '${name}' falhou (exit ${rc}). Veja ${LOG}."
    return "${rc}"
  fi
}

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
  echo "no-network" > "${FAILED_MARKER}"
  exit 1
fi

# Libera sudo temporariamente apenas para rodar o setup como usuario comum
echo "${TARGET_USER} ALL=(ALL) NOPASSWD:ALL" > "${SUDOERS_TMP}"
chmod 0440 "${SUDOERS_TMP}"

OVERALL_OK=1

# 1. Instalacao principal (pacotes, kernel backports, GPU, audio/PipeWire, labwc, reims-ctl, painel)
run_stage "01-install" su - "${TARGET_USER}" -c "cd '${PROJECT_DIR}' && ./install.sh" || OVERALL_OK=0

# 2. Garantir migracao Wi-Fi para NetworkManager (para redes aparecerem no painel)
if [[ -x "${PROJECT_DIR}/scripts/enable-wifi-nm.sh" ]]; then
  run_stage "02-wifi-nm" su - "${TARGET_USER}" -c "cd '${PROJECT_DIR}' && ./scripts/enable-wifi-nm.sh --yes" || true
fi

# 3. Garantir audio PipeWire/WirePlumber ativo para o usuario (audio + microfone)
run_stage "03-audio" su - "${TARGET_USER}" -c "systemctl --user enable --now pipewire pipewire-pulse wireplumber >/dev/null 2>&1 || true" || true

# 4. Configurar modo de boot padrao (Painel Visual fullscreen) e auto-CLI
run_stage "04-boot-mode" su - "${TARGET_USER}" -c "
  cd '${PROJECT_DIR}' && ./scripts/enable-autostart.sh --cli-on || true
  mkdir -p ~/.config/reims-book
  echo panel > ~/.config/reims-book/boot-mode
" || true

# 5. Reaplicar tema GRUB caso o update-grub do kernel backports tenha mudado a config
if [[ -x "${PROJECT_DIR}/scripts/install-grub-theme.sh" && -d /boot/grub ]]; then
  run_stage "05-grub" su - "${TARGET_USER}" -c "cd '${PROJECT_DIR}' && ./scripts/install-grub-theme.sh" || true
fi

# Desabilita o firstboot para evitar loop infinito em boots seguintes
systemctl disable reims-firstboot.service >/dev/null 2>&1 || true

if [[ "${OVERALL_OK}" -eq 1 ]]; then
  rm -f "${FAILED_MARKER}"
  touch "${MARKER}"
  echo ""
  echo "================================================================"
  echo " [ReimsBox First Boot] Concluido com sucesso!"
  echo "================================================================"
  echo " No proximo boot, o Painel Visual (reimsbox-panel) abre direto."
  echo " Recomenda-se trocar a senha padrao com: passwd"
  echo " Reinicie com: sudo reboot"
else
  echo "stage-failed" > "${FAILED_MARKER}"
  echo ""
  echo "================================================================"
  echo " [ReimsBox First Boot] Finalizado com avisos/erros."
  echo "================================================================"
  echo " O servico foi desabilitado para evitar loop no boot."
  echo " Revise o log em: ${LOG}"
  echo " Para tentar novamente: sudo rm -f ${FAILED_MARKER} && sudo systemctl enable --now reims-firstboot.service"
  exit 1
fi
