# Changelog — ReimsBox

## [Unreleased]

## v1.2.0 — 2026-12-30
Grande salto de identidade visual (**macOS Tahoe Liquid Glass**), **ISO Live Visual**, compositor **Sway**, gerenciamento multi-monitor, modo bateria automático, backup/restore portável, HTTPS e melhorias em todo o fluxo.

### Adicionado
- **ISO Live Visual Tahoe (`iso/build-live-iso.sh`, `iso/live-installer/`):** instalador gráfico próprio em **Sway + WebKitGTK kiosk** com barra visual de partições, 3 modos (**Espaço vazio / Dual-Boot seguro**, **Disco inteiro**, **Manual + GParted**), escolha prévia do macOS (Sequoia/Tahoe) e suporte a `reims-vgpu` offline (`#37`, `#42`).
- **Identidade visual Tahoe Glass (`assets/logo.svg`, `assets/banner.svg`, `iso/reims-installer-assets.py`, `scripts/generate-refind-assets.py`):** cubo em camadas adotado no painel, instalador e temas de boot (`#38`).
- **Backup/Restore portável de VM, telemetria dedicada de GPU/ventoinha e HTTPS `8443` (`panel/backup.py`, `panel/security.py`, `panel/telemetry.py`):** `#36`.
- **Gestos nativos de touchpad (`evdev` / `input` + `SDL_VIDEO_DRIVER=wayland`):** `#40`, `#41`.
- **Acesso Rápido na Rede / Port-Forward em 1 clique (`GET/POST /api/vm/forwards`):** novo card na aba **Sistema** com toggles nativos para **Deskflow (`24800`)**, **LocalSend (`53317` TCP/UDP)** e **SMB (`1445 → 445`)** via `reims-ctl set --forward`, preservando regras customizadas existentes e exibindo o endereço IP pronto com botão **Copiar** (sem túnel SSH).
- **Visual do painel estilo macOS Tahoe / Liquid Glass (`panel/static/style.css`, `panel/static/index.html`):** sidebar flutuante em vidro translúcido (sem *traffic lights*, mantendo apenas a logo), fundo atmosférico oceânico/aurora, cards e modais com cantos amplos (`22–26px`) e brilho especular de borda, botões/cápsulas *pill*, *switches* e *sliders* com knob oval icônicos do Tahoe e dock flutuante no mobile.
- **Consumo instantâneo (W) no `ReimsBoxBattery.app` v1.2.0 (`panel/app.py`, `macos/ReimsBattery.swift`):** `get_battery_info()` expõe `power_watts` (via `power_now` ou `voltage_now × current_now`), exibido no menu (`Consumo` / `Carregando`) com toggle opcional **Mostrar W na barra** persistido em `UserDefaults`.
- **Modo energia automático tomada/bateria (`scripts/run-vm-session.sh`, `scripts/launch-vm.sh`, `scripts/enable-laptop-controls.sh`, `scripts/apply-host-tuning.sh`, `panel/app.py`):** detecta descarga via `BAT*/status`, mantém `scaling_governor=powersave` + `EPP=balance_power` + `PIPEWIRE_LATENCY=512/48000` na bateria (e `performance` + `256/48000` na tomada/desktop), evita wakeups do `hz_guard` a cada 10s em tela única `60 Hz` na bateria, libera escrita do grupo `video` em `cpufreq`, sincroniza `EPP` ao trocar `platform_profile` no painel/`ReimsBoxBattery.app` e desativa `damon_stat` (telemetria ligada por padrão no kernel 7.3+ que mantinha `kdamond.0` consumindo ~7% CPU).
- **Teclas de brilho `Fn` e slider no `ReimsBoxBattery.app` (`scripts/brightness-control.sh`, `scripts/enable-laptop-controls.sh`, `scripts/configure-display.sh`, `panel/app.py`, `macos/ReimsBattery.swift`):** mapeia `XF86MonBrightnessUp`/`XF86MonBrightnessDown` no Sway (e fallback `labwc`) para ajuste direto em `/sys/class/backlight/*/brightness` (prioriza `type=raw`, piso mínimo de `5%`, fallback `brightnessctl`) com permissão automática para o grupo `video`, adiciona `GET/POST /api/brightness` (exposto também em `GET /api/battery`) e atualiza o **`ReimsBoxBattery.app` v1.1.0** com slider nativo de brilho + fallback `curl` em chamadas `POST`.
- **Migração para Sway como compositor Wayland principal (com fallback `labwc`/`wlr-randr`):** `install.sh`, `scripts/setup-all.sh`, `scripts/fix-audio-touchpad.sh`, `scripts/launch-vm.sh`, `scripts/launch-panel.sh`, `scripts/configure-display.sh` e `scripts/run-vm-session.sh` passam a usar **`sway` + `swaymsg` (IPC JSON nativo)**, `SWAY_UNSUPPORTED_GPU=true` / `--unsupported-gpu` em NVIDIA, detecção automática de layout `XKB` (ABNT2), DPMS nativo via `swayidle`, **Adaptive Sync (VRR)** por monitor, resgate automático de `Display 0` ao desconectar monitor externo e botão **Trazer tela principal** (`POST /api/display/focus-primary`) no painel.
- **Atualizador do motor `reims-ctl` no painel (`GET /api/system/reims-engine`, `POST /api/system/reims-engine/update`, `scripts/update.sh`):** novo card **Motor reims-ctl (reims-vgpu)** na aba **Sistema** com consulta opcional das versões **Estável**, **Nightly** e **Master** no GitHub e botões para atualizar via binário **pré-compilado** (`stable`/`nightly` via `reims-ctl update` / `get.sh`) ou **compilando direto no host** (`~/.local/src/reims-vgpu` + `install-ctl.sh --yes --update`). `scripts/update.sh` ganha `--reims-mode auto|stable|nightly|source` e `--reims-only` (sem precisar reiniciar o painel).
- **Gerenciador visual de monitores no painel:** pré-visualização interativa proporcional (`#dispPreview`), seletor por tela (`eDP-1` / `DP-1` / `HDMI-A-1`), resolução/Hz/escala (`1.0× / 1.25× / 1.5× / 2.0×`) individuais, definição de **monitor principal** e modos de exibição (**Estender** / **Espelhar** / **Só interna** / **Só externa**) persistidos em `display.json` e aplicados via `wlr-randr` + `reims-ctl`.
- **Wireless / Bluetooth / AirDrop nativo (`GET/POST /api/vm/wireless`):** toggle na aba **Sistema** para `reims-ctl set --wireless` e botão para instalar `reims-ctl bluetooth-sharing install` (com nota de compatibilidade para macOS `15.8.5`, `26.6.2` e `26.7.2`).
- **Seletor de posição multi-monitor (`Acima` / `Direita` / `Esquerda` / `Abaixo`):** quando 2+ monitores estão conectados, o card **Monitor & Taxa de Atualização (Hz)** exibe os botões para posicionar a tela externa centralizada via `wlr-randr --pos`, persistindo em `display.json` e reaplicando automaticamente no boot via `scripts/configure-display.sh`.
- **Detecção automática multi-monitor (zero-config):** `scripts/configure-display.sh` detecta até 4 monitores conectados (`eDP-*` primeiro, depois `DP-*`/`HDMI-*`), remove `MoveTo`/`ResizeTo` do `labwc/rc.xml` com 2+ telas (evitando empilhar janelas) e sincroniza automaticamente `reims-ctl set --displays --resolution --borderless true --refresh-rate` antes de iniciar a VM em `scripts/launch-vm.sh`. O painel web exibe todas as telas detectadas em `/api/display`.
- **Terminal embutido no painel web (`GET /api/terminal/info`, `POST /api/terminal/exec`):** nova aba **Terminal** na sidebar com console escuro, `cd` persistente, histórico (`↑/↓`), atalhos rápidos (`free -h`, `reims-ctl list`, `wlr-randr`, `swap/zram`, `/dev/dri`), proteção por PIN e `sudo -n` para nunca travar sem TTY.
- **mDNS (`.local`) + `ReimsBox Deskflow Bridge`:** `install.sh` instala `avahi-daemon` + `libnss-mdns` e `scripts/enable-port-forward.sh` (integrado ao `setup-all.sh`) habilita `<hostname>.local` fixo na LAN e `GatewayPorts clientspecified` no `sshd`. A aba **Apps** agora traz o instalador offline do **ReimsBox Deskflow Bridge** (`GET /api/apps/deskflow/install.sh`) expondo a porta `24800` através do NAT do QEMU.
- **Testes automatizados & CI expandido (`tests/test_panel.py`, `.github/workflows/ci.yml`):** testes unitários em stdlib para parser **EDID** (base/CTA-861), `list_vms_structured`, `update_vm_toml`, `get_setup_state`, `build_apps_catalog` e `get_host_health`, além de compilação de todos os `.py` e build check de `macos/ReimsBattery.swift` em `macos-latest`.
- **Painel de diagnóstico de setup (`GET /api/system/state`):** card **Diagnóstico de Setup (First-Boot)** na aba **Sistema** exibindo status geral, cada etapa com duração/badge e log em caso de erro ou aviso.
- **First-boot em 2 fases claras (`iso/preseed.cfg` + `iso/reims-firstboot.sh`):** Fase 1 offline no `preseed` (`zram`, `journald`, GRUB e `state.json` inicial) e Fase 2 online com registro detalhado por etapa (`stages[]`) em `/var/lib/reimsbox/state.json`.
### Corrigido
- **Status real e guarda de `sudo` em Wireless / Bluetooth / AirDrop (`panel/app.py`, `panel/static/index.html`, `panel/static/app.js`):** corrige chamada `reims-ctl bluetooth-sharing` (sem subcomando inválido `status`), exibe status real do serviço Bluetooth e motivo do **AirDrop** no card, adiciona fallback sem `tomllib` e evita travamento pedindo senha `sudo` sem TTY ao clicar em **Instalar BT/AirDrop**.
- **Slider de brilho em tempo real no `ReimsBoxBattery.app` (`macos/ReimsBattery.swift`):** agenda o debounce no `RunLoop.Mode.common` (funciona enquanto o `NSMenu` está aberto em `.eventTracking`), envia `POST` via fila serial com `/usr/bin/curl` (sem travamento de timeout do `URLSession` sob ATS/Local Network Privacy), pausa reconstrução do menu enquanto aberto (`NSMenuDelegate`) e atualiza `CFBundleShortVersionString` para `1.1` no instalador inline de `panel/app.py`.
- **Estabilidade multi-monitor (`panel/app.py`, `scripts/configure-display.sh`, `scripts/run-vm-session.sh`, `panel/static/app.js`):** impede vazamento de resolução do monitor secundário para `eDP-1`, preserva strings decimais exatas de Hz (`59.999001Hz`), aplica `--mode`/`--scale` apenas no monitor editado/divergente, exibe erro real quando o `wlr-randr` recusa uma configuração, calcula posições por dimensão lógica (`w/scale`, `h/scale`), sai automaticamente de `Só interna`/`Só externa` ao editar uma tela desligada, evita limitar monitores `120 Hz` a `60 Hz` via `--refresh-rate auto` / `REIMS_VGPU_WINDOW_REFRESH_RATE` quando as taxas diferem, adiciona atalho seguro `Ctrl+Alt+Tab` (`NextWindow`) no `labwc/rc.xml` para resgatar `Display 0` após desconectar HDMI/DP e corrige inicialização de `#wlVmSelect`.
- **Parser EDID restaurado na `main`:** `_parse_dtd` / `_parse_edid_modes` (que havia ficado em commit pós-merge do PR #2) reintegrado em `panel/app.py` + `rates_source` em `panel/static/app.js`.
- **Splash silencioso completo (boot + shutdown):** `scripts/install-plymouth-theme.sh` configura `ShowDelay=0` no Plymouth, suprime mensagens de texto sobre o ícone pulsante, aplica `ShowStatus=no` / `LogLevel=err` no systemd, remove cursor piscando (`vt.global_cursor_default=0`) e silencia mensagens `"Loading Linux / initial ramdisk"` do GRUB.
- **Boot Picker horizontal UEFI (`rEFInd`):** `scripts/install-refind-theme.sh` + `scripts/generate-refind-assets.py` (stdlib pura) agora são o padrão em sistemas UEFI no `scripts/setup-all.sh` (com `--hide-grub`), substituindo o ícone do Debian pelo **ReimsBox** e exibindo **Windows**, **Ubuntu** e outras distros lado a lado (GRUB permanece apenas como fallback Legacy/BIOS).
- **Página "Apps" na sidebar do painel web (`panel/app.py`, `panel/static/`):** catálogo offline para instalar/atualizar utilitários nativos macOS pela rede local (`GET /api/apps`, `/api/apps/battery/install.sh` e `/api/apps/battery/ReimsBattery.swift`), já trazendo o **ReimsBox Battery**.
- **Indicador nativo de bateria na barra de menus do macOS (`macos/ReimsBattery.swift` + `macos/install-battery-menubar.sh`):** app leve em Swift/AppKit (`~10 MB` RAM) que consulta `GET /api/battery` no host Debian, exibe ícone SF Symbols + `%` + saúde + limite de carga (`80%` / `85%` / `100%`) + perfil térmico e **se oculta automaticamente** em desktops sem bateria.
- **First-boot animado estilo appliance (`iso/reims-firstboot.sh`):** exibe checklist limpa com spinner, tempo por etapa e ícones `[✓]` / `[!]` / `[✗]` (com fallback ASCII), gravando toda a saída detalhada em `/var/log/reims-book-firstboot.log` e estado em `/var/lib/reimsbox/state.json`.
- **Otimizações de runtime KVM / Vulkan / CPU:** cache persistente de shaders (`MESA_SHADER_CACHE_MAX_SIZE=2G`, `__GL_SHADER_DISK_CACHE_SIZE=2G`), I/O `dirty_background_ratio=5` / `dirty_ratio=15`, `transparent_hugepage=madvise`, governor `performance` enquanto a VM roda (restaurado ao sair) e log persistente em `~/.local/state/reims-book/last-session.log`.
- **Helper compartilhado `scripts/lib-session.sh`:** unifica ambiente Wayland, `XCURSOR`, cache de GPU e preparação de `labwc/rc.xml` entre `launch-panel.sh` e `launch-vm.sh`.
- **Chips de saúde estendidos no painel:** adiciona verificações de `zram` e `NetworkManager` em `/api/status`.
### Corrigido
- **Áudio em desktops multi-placa:** `scripts/setup-all.sh` agora sobe os mixers ALSA de **todas** as placas em `/proc/asound/cards` para `100% unmute` (não apenas `card 0`).
- **Seletor de taxa de atualização (Hz) do monitor:** `scripts/configure-display.sh` detecta dinamicamente o conector DRM `connected` (notebook ou desktop) e aplica resolução/Hz via `wlr-randr`; painel web adiciona `/api/display` e card **Monitor & Taxa de Atualização (Hz)** na aba **Sistema**.
- **Script unificado `scripts/setup-all.sh` ("Reparar tudo"):** configura/repara de uma só vez tuning (`sysctl`/`zram`/`journald`), PipeWire/WirePlumber, monitor/`labwc`, controles térmicos/bateria (DMI), migração Wi-Fi → NetworkManager, GRUB/Plymouth e padrões de boot. Disponível via `reimsbox repair` e botão **Reparar tudo** no painel (`/api/system/repair`).
- **Monitoramento visual aprimorado no painel:** grade de telemetria ao vivo (`CPU`, `RAM`, `Disco`, `Temp`), sparkline com linhas de referência e exibição real do modelo do dispositivo via DMI (`sys_vendor` / `product_name`).
### Alterado
- **First-boot unificado e sem loop:** `iso/reims-firstboot.sh` usa *checkpoints* por etapa (`/var/lib/reimsbox/stages/`), executa migração Wi-Fi (`NetworkManager`) + PipeWire/WirePlumber + GRUB e desabilita o serviço após concluir ou falhar.
- **Tema GRUB antes do 1º reboot:** `iso/preseed.cfg` aplica `scripts/install-grub-theme.sh` no `late_command` dentro de `/target`.
- **Scripts agnósticos de hardware:** `scripts/enable-laptop-controls.sh` só carrega `samsung_galaxybook` quando o DMI indica Samsung; referências fixas a `Galaxy Book2` / `Samsung` removidas dos scripts e docs.

## v1.1.0 — 2026-12-28
Grande evolução de usabilidade, kiosk visual fullscreen, áudio/microfone, Wi-Fi e organização do projeto.

### Adicionado
- **Painel Visual em Tela Cheia (WebKitGTK Kiosk):**
  - `scripts/panel-kiosk.py` + `scripts/launch-panel.sh` + atalho global `reimsbox-panel` e opção **`G`** na CLI `reimsbox`.
  - **Handoff Kiosk → macOS:** clicar em **Iniciar** no modo kiosk fecha o painel e abre a VM em tela cheia (`reimsbox://launch-vm/<nome>`), com contagem de 5s para desligar o Debian ao encerrar o macOS.
  - Botão **Terminal** (`reimsbox://exit`) e seletor **Ao cancelar o autoboot** (`Painel Visual` / `CLI` / `Bash`) na aba **Sistema**.
- **Rede & Wi-Fi direto no painel (`nmcli`):**
  - Card **Rede & Wi-Fi** na aba **Sistema** com busca (`--rescan yes` + fallback), locale `LC_ALL=C`, diagnóstico de interface `unmanaged` e fallback automático `wpa-psk` quando `key-mgmt` está ausente.
  - **`scripts/enable-wifi-nm.sh`** (integrado ao `install.sh`): adiciona usuário ao grupo `netdev`, cria regra **PolicyKit** (`/etc/polkit-1/rules.d/50-reimsbox-networkmanager.rules`), encerra `wpa_supplicant` antigo do `ifupdown` e migra `wl*` do `/etc/network/interfaces` para o NetworkManager.
- **Entrada de Áudio (Microfone) & Plugins:**
  - Volume (`0–150%`), mudo e seletor de microfone padrão (filtrando `.monitor`) na aba **Áudio**.
  - **Supressão de ruído nativa (WebRTC / PipeWire)** com AEC e AGC (`98-reimsbox-mic.conf`, latência `480/48000` = 10 ms) + suporte automático a **RNNoise LADSPA** quando instalado e detecção de plugins `LADSPA`, `LV2`, `VST` e `VST3`.
- **Card guiado de primeiro uso:** passo a passo na aba **Início** (`1. Wi-Fi → 2. Criar VM → 3. Configurar Boot`) quando não há VMs.
- **Prioridade da VM:** `ionice -c 2 -n 0` e `renice -n -5` no processo da VM em `scripts/run-vm-session.sh`.
- **Proteção contra OOM (`zram` + limite do `journald`):** `install.sh` instala `systemd-zram-generator` e `scripts/apply-host-tuning.sh` configura `zram` (`zstd`, `min(ram / 2, 4096)`, prioridade `100`), limita o `systemd-journald` (`RuntimeMaxUse=16M`, `SystemMaxUse=64M`) e ajusta `vm.vfs_cache_pressure = 100`.
- **Bateria & Térmico no painel web** + `scripts/enable-laptop-controls.sh` (`charge_control_end_threshold` `80/85/100%`, `platform_profile` `quiet/balanced/performance`).
- **Atualizador `scripts/update.sh` e `reimsbox update`**, com auto-update pelo painel, detecção de commits pendentes, PWA (`/manifest.json`, `/icon.svg`), alerta de disco (`< 20 GB`), sparklines SVG, `quantum` configurável, chime de teste de som, toasts e modais bottom-sheet.
- **CI (GitHub Actions):** `.github/workflows/ci.yml` validando sintaxe Bash, `py_compile`, quebras LF e SVGs.

### Alterado / Corrigido
- **Refatoração do painel:** HTML, CSS e JS separados de `panel/app.py` (4.738 → ~1.930 linhas) para `panel/static/{index.html,style.css,app.js}` com cache gzip em memória.
- **UI/CSS do painel:** sidebar widescreen (`224px` em `≥ 1024px`) **fixa no scroll** (`position: fixed` + `overflow-x: clip`), contraste WCAG AA (`--muted: #9499a4`), grids balanceados em **Áudio** e **Sistema**, `.badge`, checkboxes estilizados, scrollbars finas e transições explícitas.
- **Correção de delay no Equalizador (PipeWire):** `default.clock.max-quantum` travado no próprio `quantum` escolhido, `audio.rate = 48000` e `node.latency` fixado no `filter-chain` do EQ.
- **Estabilidade `labwc` & boot:** `Alt+Tab`/`Alt+Space` passados direto ao macOS (`<action name="None" />`), `PyGIWarning` do `Gdk 3.0` zerado, proteção contra abrir kiosk via SSH e criação de `reimsbox-panel` no `update.sh`.
- **CLI `reimsbox`:** redesenhada com logo ASCII `REIMSBOX`, KPIs, badges de saúde, menu em 2 colunas, assistente de primeiro uso e atalho `G` (Painel visual fullscreen).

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
