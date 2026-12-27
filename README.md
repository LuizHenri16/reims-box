# ReimsBox — Appliance leve Debian 13 para VMs macOS

Transforme qualquer **desktop ou notebook x86-64** (Intel, AMD Radeon ou NVIDIA RTX/GTX 16+) em um host ultraleve dedicado a VMs **macOS Sequoia (15)** e **Tahoe (26)** usando **Debian 13 + Kernel 7.3+ + KVM + `reims-vgpu` (`reims-ctl`)**.

Conta com:
- **Detecção automática de GPU** (**Intel** + SOF audio, **AMD Radeon** e **NVIDIA** + Vulkan).
- **Compositor leve `labwc`** com tela cheia sem bordas, **detecção automática de resolução**, **`tap-to-click`** e **rolagem natural** no touchpad.
- **Autoboot direto no macOS** (3s para cancelar) + **desligamento automático do Debian** ao desligar o macOS (5s para cancelar).
- **CLI interativa `reimsbox`** (abre automaticamente se você cancelar o autoboot — pode ser ligada/desligada!).
- **Painel web mobile** na porta **`8088`** (100% Python stdlib, offline, grafite + menta + âmbar).
- **Tema GRUB ReimsBox** minimalista preservando o Windows no dual-boot (`os-prober`).

## Estrutura

- `install.sh` — Instalador principal (auto-detecta Intel/AMD/NVIDIA, kernel `trixie-backports`, áudio, `labwc`, `reims-ctl`, CLI `reimsbox`, painel web e tema GRUB).
- `scripts/reimsbox-cli.py` — CLI interativa (`reimsbox`): iniciar/parar/criar/editar VM, expandir disco, ejetar instalador, alternar Autoboot & Auto-CLI, diagnóstico, Wi-Fi e energia.
- `scripts/launch-vm.sh` — Abre a VM via `labwc -S` (com *fallback* para `cage`).
- `scripts/run-vm-session.sh` — Mantém a sessão Wayland viva enquanto o processo da VM estiver rodando.
- `scripts/enable-autostart.sh` — Liga/desliga **Autoboot da VM** e **Auto-CLI (`reimsbox`)** no `tty1`.
- `scripts/install-grub-theme.sh` — Instala o tema GRUB **ReimsBox** (com backup em `/etc/default/grub.bak`).
- `scripts/fix-audio-touchpad.sh` — Aplica `firmware-sof-signed`, PipeWire/ALSA e `labwc` em instalações existentes.
- `scripts/create-sequoia.sh` — Cria rapidamente VMs `sequoia` ou `tahoe` via terminal.
- `scripts/connect-wifi.sh` — Conecta no Wi-Fi via `nmcli`.
- `panel/app.py` — Painel web mobile responsivo (CPU/RAM/disco, recomendação automática de hardware, edição de `vm.toml`, expandir disco, ejetar instalador, toggles de Autoboot/Auto-CLI e energia).
- `iso/` — Gerador da ISO bootável Debian 13 + `preseed.cfg` (particionamento **manual** seguro para dual-boot).

## Uso rápido (após instalar o Debian 13)

```bash
chmod +x install.sh scripts/*.sh
./install.sh
sudo reboot
```

Após reiniciar:
- Digite **`reimsbox`** no terminal/SSH para abrir a CLI interativa.
- Acesse **`http://<IP_DO_HOST>:8088`** no celular ou PC.
- Para ativar o autoboot direto no macOS (e Auto-CLI ao cancelar):
  ```bash
  ~/reims-book/scripts/enable-autostart.sh
  ```
- Comandos de controle rápido:
  - `~/reims-book/scripts/enable-autostart.sh --off` (desativa autoboot)
  - `~/reims-book/scripts/enable-autostart.sh --cli-off` (desativa abertura automática da CLI)
  - `~/reims-book/scripts/enable-autostart.sh --cli-on` (reativa abertura automática da CLI)

## Dica por hardware

- **Notebooks Intel (ex.: Iris Xe):** comece com **macOS Sequoia (15)** para melhor fluidez e estabilidade via Vulkan.
- **Desktops com GPU dedicada (AMD Radeon / NVIDIA RTX):** **Sequoia (15)** e **Tahoe (26)** funcionam muito bem — lembre-se de desativar o **Secure Boot** na BIOS para carregar módulos NVIDIA.

## Gerar a ISO v3

Veja [iso/README-ISO.md](iso/README-ISO.md).
