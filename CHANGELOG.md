# Changelog — ReimsBox

## [Unreleased]
### Adicionado
- **Proteção contra OOM (`zram` + limite do `journald`):** `install.sh` instala `systemd-zram-generator` e `scripts/apply-host-tuning.sh` configura `zram` (`zstd`, `min(ram / 2, 4096)`, prioridade `100`), limita o `systemd-journald` (`RuntimeMaxUse=16M`, `SystemMaxUse=64M`) e ajusta `vm.vfs_cache_pressure = 100` para hosts com RAM justa (ex.: 16 GB).
- **CI (GitHub Actions):** workflow `.github/workflows/ci.yml` validando sintaxe Bash, `py_compile`, quebras LF e SVGs.
- **Atualizador `scripts/update.sh` e `reimsbox update`:** atualiza scripts/painel via `git pull`, valida `py_compile`, reinicia `reims-panel` e suporta `--reims`.
- **Painel PWA + alerta de disco:** `/manifest.json`, `/icon.svg` e aviso visual quando o disco livre cai abaixo de 20 GB.
- **Latência de áudio configurável (`quantum`):** seletor `128 / 256 / 512 / 1024` na aba **Áudio** (`10-reimsbox-lowlatency.conf`).
- **Mini-gráficos (*sparklines* SVG):** histórico em memória de CPU, RAM e temperatura na *Visão Geral*.
- **USB & backups:** botão **USB** (`reims-ctl usb` / `lsusb`) nos logs, download de `vm.toml` e backup JSON dos presets do EQ.
- **Assistente de primeiro uso na CLI (`reimsbox`):** quando não há nenhuma VM criada, guia a criação da primeira VM e opcionalmente ativa o autoboot.
- **Bateria & Térmico no painel web** (`panel/app.py`):
  - Chip `Bateria` no topo e card `Bateria & Térmico` (exibidos automaticamente apenas em notebooks com `BAT*`).
  - Porcentagem, status, saúde (%) e **limite de carga (`80%` / `85%` / `100%`)** via `charge_control_end_threshold`.
  - **Perfil térmico (`platform_profile`)**: `Silencioso` (`quiet`), `Balanceado` (`balanced`) e `Performance` (`performance`) + leitura de RPM quando exposto.
- **Helper `scripts/enable-laptop-controls.sh`** (integrado automaticamente ao `install.sh`): carrega `samsung_galaxybook` e libera permissões seguras (grupo `video`) para `charge_control_end_threshold` e `platform_profile`.

## v1.0.0 — 2026-12-27
Primeira versao estavel e generalizada do **ReimsBox** (desktops e notebooks x86-64, Intel / AMD / NVIDIA).

### Adicionado
- **CLI interativa `reimsbox`** (`scripts/reimsbox-cli.py`) — gerencia VMs, snapshots, GPU Vulkan, autostart/auto-CLI, diagnostico, Wi-Fi e energia.
- **Painel web mobile** (`panel/app.py`) em Python stdlib (100% offline, design system grafite + menta + ambar):
  - Dashboard com barras/gauges de RAM, disco, CPU, **temperatura CPU/GPU** e recomendacao dinamica de hardware.
  - Cards por VM com `cpus`, `memory_mib`, `resolution`, `borderless`, botao **Definir como boot padrao**, **Ejetar instalador**, **Expandir disco (`qemu-img resize`)** e **Snapshots (`qemu-img snapshot`)**.
  - Aba **Audio & Equalizador** (PipeWire / `pactl`): volume, mudo, troca de saida/perfil, EQ de 5 bandas nativo com presets prontos e **presets personalizados**.
  - **Seletor de GPU Vulkan** (`VK_ICD_FILENAMES` / `VK_DRIVER_FILES`) para hosts multi-GPU.
  - **PIN opcional** (PBKDF2-HMAC-SHA256 + cookie `HttpOnly`) com recuperacao via `reimsbox --clear-pin`.
  - Toggles de **Autostart**, **Auto-CLI** e energia do host (**Reiniciar / Desligar**).
- **Instalador generalizado** (`install.sh`):
  - Auto-detecta **Intel** (`firmware-sof-signed` + `intel-media-va-driver`), **AMD Radeon** (`firmware-amd-graphics`) e **NVIDIA** (`nvidia-driver` + `nvidia-vulkan-icd` com checagem de **Secure Boot**).
  - Instala kernel `trixie-backports` (>=7.2), `labwc`, `pulseaudio-utils`, baixa latencia no PipeWire (`quantum = 256`), `loginctl enable-linger`, silencia avisos ACPI e instala o tema GRUB **ReimsBox**.
- **Boot / sessao automatica:**
  - `scripts/launch-vm.sh` + `scripts/run-vm-session.sh` (`labwc -S` segurando a sessao viva ate o macOS realmente encerrar).
  - `scripts/enable-autostart.sh` (3s para cancelar no boot → abre CLI `reimsbox`; 5s para cancelar ao encerrar o macOS → desliga o Debian).
- **Tema GRUB ReimsBox** (`scripts/install-grub-theme.sh`) mantendo Windows em dual-boot via `os-prober`.
- **Gerador de ISO bootavel Debian 13** (`iso/build-iso.sh` + `iso/preseed.cfg` com particionamento **manual** seguro).
