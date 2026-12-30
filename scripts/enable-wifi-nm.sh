#!/usr/bin/env bash
set -euo pipefail

# Migra interfaces Wi-Fi de /etc/network/interfaces (ifupdown) para o NetworkManager
# para que o painel web e a CLI ReimsBox consigam listar e conectar redes Wi-Fi.
# Uso: ./scripts/enable-wifi-nm.sh [--yes]

YES=0
for arg in "$@"; do
  case "${arg}" in
    -y|--yes) YES=1 ;;
    -h|--help)
      echo "Uso: ./scripts/enable-wifi-nm.sh [--yes]"
      exit 0
      ;;
    *)
      echo "Opcao desconhecida: ${arg}"
      exit 1
      ;;
  esac
done

if [[ "${EUID}" -eq 0 ]]; then
  echo "Erro: execute como usuario comum (nao root). O script pedira sudo quando necessario."
  exit 1
fi

if ! command -v nmcli >/dev/null 2>&1; then
  echo "Erro: nmcli nao encontrado. Instale com: sudo apt-get install -y network-manager"
  exit 1
fi

if [[ -n "${SSH_TTY:-}" && "${YES}" -eq 0 ]]; then
  echo "AVISO: voce esta em uma sessao SSH."
  echo "Reiniciar o NetworkManager pode derrubar a conexao Wi-Fi temporariamente."
  echo "Recomendado rodar no teclado local (/dev/tty1)."
  read -r -p "Deseja continuar mesmo assim? [s/N] " ANS
  if [[ ! "${ANS}" =~ ^[sSyY]$ ]]; then
    echo "Cancelado."
    exit 0
  fi
fi

TARGET_USER="${USER}"
IFACES="/etc/network/interfaces"
NM_CONF="/etc/NetworkManager/NetworkManager.conf"

echo "==> [1/4] Adicionando '${TARGET_USER}' ao grupo 'netdev' e liberando Polkit para o painel..."
if getent group netdev >/dev/null 2>&1; then
  sudo usermod -aG netdev "${TARGET_USER}" || true
fi
if [[ -d /etc/polkit-1/rules.d ]]; then
  sudo tee /etc/polkit-1/rules.d/50-reimsbox-networkmanager.rules >/dev/null <<'EOF'
polkit.addRule(function(action, subject) {
    if (action.id.indexOf("org.freedesktop.NetworkManager.") === 0 &&
        subject.isInGroup("netdev")) {
        return polkit.Result.YES;
    }
});
EOF
  sudo chmod 0644 /etc/polkit-1/rules.d/50-reimsbox-networkmanager.rules
fi

echo "==> [2/4] Habilitando managed=true no NetworkManager..."
if [[ -f "${NM_CONF}" ]]; then
  if grep -qE '^managed=false' "${NM_CONF}"; then
    sudo sed -i 's/^managed=false/managed=true/' "${NM_CONF}"
  elif ! grep -qE '^\[ifupdown\]' "${NM_CONF}"; then
    printf '\n[ifupdown]\nmanaged=true\n' | sudo tee -a "${NM_CONF}" >/dev/null
  fi
fi

SAVED_SSID=""
SAVED_PSK=""

echo "==> [3/4] Verificando ${IFACES} e ${IFACES}.d/*..."
migrate_iface_file() {
  local fpath="$1"
  if ! sudo test -f "${fpath}"; then
    return 0
  fi
  if ! sudo grep -qE '^\s*(allow-hotplug|auto|iface)\s+wl' "${fpath}" 2>/dev/null; then
    return 0
  fi

  local f_ssid f_psk f_mode bak tmp_file
  f_ssid="$(sudo awk '/^\s*wpa-ssid\s+/ { $1=""; sub(/^\s+/, ""); print; exit }' "${fpath}" | tr -d '\r"' || true)"
  f_psk="$(sudo awk '/^\s*wpa-psk\s+/ { $1=""; sub(/^\s+/, ""); print; exit }' "${fpath}" | tr -d '\r"' || true)"
  if [[ -z "${SAVED_SSID}" && -n "${f_ssid}" ]]; then
    SAVED_SSID="${f_ssid}"
    SAVED_PSK="${f_psk}"
  fi

  bak="${fpath}.reimsbox.bak"
  if ! sudo test -f "${bak}"; then
    sudo cp -p "${fpath}" "${bak}"
    echo " -> Backup salvo em ${bak}"
  fi

  f_mode="$(sudo stat -c '%a' "${fpath}" 2>/dev/null || echo '600')"
  # Se havia senha wpa-psk comentada, nunca deixa world-readable
  if [[ -n "${f_psk}" ]]; then
    f_mode="600"
  fi

  tmp_file="$(mktemp)"
  sudo awk '
    /^\s*(allow-hotplug|auto|iface)\s+wl/ {
      in_wl = 1
      print "# [ReimsBox NM] " $0
      next
    }
    in_wl {
      if ($0 ~ /^\s*$/ || $0 ~ /^\s*(source|allow-|auto|iface|mapping)\s+/) {
        in_wl = 0
        print $0
      } else {
        print "# [ReimsBox NM] " $0
      }
      next
    }
    { print $0 }
  ' "${fpath}" > "${tmp_file}"
  sudo install -m "${f_mode}" "${tmp_file}" "${fpath}"
  rm -f "${tmp_file}"
  MIGRATED_ANY=1
  echo " -> Bloco(s) Wi-Fi comentados em ${fpath} (modo ${f_mode})."
}

MIGRATED_ANY=0
migrate_iface_file "${IFACES}"
if sudo test -d "${IFACES}.d"; then
  while IFS= read -r subf; do
    [[ -n "${subf}" ]] && migrate_iface_file "${subf}"
  done < <(sudo find "${IFACES}.d" -maxdepth 1 -type f ! -name '*.bak' 2>/dev/null | sort)
fi
if [[ "${MIGRATED_ANY}" -eq 0 ]]; then
  echo " -> Nenhuma interface Wi-Fi ativa encontrada em ${IFACES} ou ${IFACES}.d/."
fi

echo "==> [4/4] Encerrando wpa_supplicant antigo (ifupdown) e reiniciando NetworkManager..."
# O ifupdown deixa um wpa_supplicant por interface (-i wl... / .pid) segurando a placa;
# isso impede o wpa_supplicant D-Bus do NetworkManager de assumir o Wi-Fi.
for pidfile in /run/wpa_supplicant.*.pid; do
  if [[ -f "${pidfile}" ]]; then
    OLD_PID="$(cat "${pidfile}" 2>/dev/null || true)"
    if [[ -n "${OLD_PID}" ]]; then
      sudo kill "${OLD_PID}" 2>/dev/null || true
    fi
    sudo rm -f "${pidfile}"
  fi
done
sudo pkill -f '[w]pa_supplicant.*-i wl' 2>/dev/null || true
sleep 1
sudo rfkill unblock wifi 2>/dev/null || true
sudo systemctl restart wpa_supplicant || true
sudo systemctl enable --now NetworkManager
sudo systemctl restart NetworkManager
if [[ -f /etc/systemd/system/reims-panel.service ]]; then
  sudo systemctl restart reims-panel || true
fi
sleep 2

if [[ -n "${SAVED_SSID}" ]]; then
  echo " -> Reconectando automaticamente em '${SAVED_SSID}'..."
  if [[ -n "${SAVED_PSK}" ]]; then
    sudo nmcli dev wifi connect "${SAVED_SSID}" password "${SAVED_PSK}" || true
  else
    sudo nmcli dev wifi connect "${SAVED_SSID}" || true
  fi
fi

echo ""
echo "================================================================"
echo " Status das interfaces no NetworkManager:"
nmcli dev || true
echo "================================================================"
echo " Pronto! Agora abra o painel em Sistema -> Rede & Wi-Fi -> Buscar redes."
