<p align="center">
  <img src="assets/banner.svg" alt="ReimsBox — macOS VM Appliance" width="100%" />
</p>

# ReimsBox — Appliance leve Debian 13 para VMs macOS

Transforme qualquer **desktop ou notebook x86-64** (**Intel**, **AMD Radeon** ou **NVIDIA RTX / GTX 16+**) em um host ultraleve dedicado a VMs **macOS Sequoia (15)** e **Tahoe (26)** usando **Debian 13 + Kernel 7.3+ + KVM + `reims-vgpu` (`reims-ctl`)**.

> Sem GNOME/KDE pesado: o Debian consome ~500 MB em *idle* e sobe a VM em tela cheia no compositor Wayland **Sway** (fallback automático para `labwc`), com áudio **PipeWire (baixa latência)**, **Wi-Fi e Bluetooth do host dentro do macOS**, **CLI interativa (`reimsbox`)**, **painel web no visual macOS Tahoe (Liquid Glass)** e **instalador visual próprio**.

**Versão atual:** [`v1.2.0 — Tahoe Live ISO`](https://github.com/LuizHenri16/reims-box/releases/tag/v1.2.0) · veja o [CHANGELOG](CHANGELOG.md).

---

## Como funciona o fluxo

<p align="center">
  <img src="assets/flow.svg" alt="Fluxo de boot do ReimsBox" width="100%" />
</p>

---

## Principais recursos

<p align="center">
  <img src="assets/features.svg" alt="Principais recursos do ReimsBox" width="100%" />
</p>

<details>
<summary><strong>Ver lista detalhada</strong></summary>

- **ISO Live Visual (Tahoe Liquid Glass):** instalador gráfico próprio (Sway + WebKitGTK) com barra visual de partições e 3 modos:
  - **Espaço vazio / Dual-Boot seguro:** usa só o espaço livre, reaproveita a EFI existente sem formatar e nunca toca em partições existentes (guardas *fail-closed*).
  - **Disco inteiro:** com confirmação digitada quando o disco não está vazio.
  - **Manual + GParted.**
  - Wi-Fi, conta de usuário, hostname, acessibilidade (tamanho de texto `A / A+ / A++`, alto contraste, `aria-*`) e **escolha prévia do macOS (Sequoia/Tahoe)**, criado automaticamente no primeiro boot.
- **Detecção automática de GPU** em `install.sh`:
  - **Intel:** `intel-media-va-driver` + `firmware-sof-signed` (áudio 12ª geração+).
  - **AMD Radeon:** `firmware-amd-graphics`.
  - **NVIDIA:** `linux-headers-amd64` + repositório oficial NVIDIA (`debian13/cuda-keyring`) com **`nvidia-open` (`580+/590+`)** compatível com kernel **`7.3+`** (com checagem de **Secure Boot**).
- **Multi-GPU (`VK_ICD_FILENAMES` / `VK_DRIVER_FILES`):** escolha qual GPU o macOS usa (ideal para PCs com vídeo integrado + placa dedicada, como Ryzen 5 5600G + RTX 4060).
- **Sessão Sway (Wayland):**
  - Janela nativa `xdg_shell` (`SDL_VIDEO_DRIVER=wayland` em GPU única), layout de teclado `XKB` automático (ABNT2), `--unsupported-gpu` em NVIDIA.
  - **Multi-monitor:** resolução/Hz/escala por tela, monitor principal, modos **Estender / Espelhar / Só interna / Só externa**, **Adaptive Sync (VRR)** e resgate automático da tela principal ao desconectar um monitor externo.
  - **Sleep de tela** via `swayidle` (`output * power off/on`), sem ser religada pelo guardião de Hz.
- **Notebook:**
  - **Modo de energia automático tomada/bateria** (`governor`, `EPP` e latência do PipeWire).
  - **Teclas de brilho `Fn`** (`XF86MonBrightnessUp/Down`) e slider de brilho.
  - Perfil térmico (`platform_profile`) e limite de carga (`80% / 85% / 100%`) em notebooks compatíveis.
- **Integração com o macOS:**
  - **Wi-Fi e Bluetooth do host repassados para a VM** (`wireless = true`), com toggle no painel.
  - **Trackpad virtual** com scroll de 2 dedos e inércia.
  - **Port-forward em 1 clique** para **Deskflow (`24800`)**, **LocalSend (`53317`)** e **SMB (`1445 → 445`)**.
- **First-boot animado & setup unificado (`scripts/setup-all.sh`):**
  - Checklist animada no primeiro boot (spinner, tempo por etapa, `[✓]` / `[!]` / `[✗]` e *checkpoints* em `/var/lib/reimsbox/stages/`, evitando loops).
  - Comando único **`reimsbox repair`** (e botão **Reparar tudo** no painel) para reaplicar tuning, áudio ALSA/PipeWire, monitor, Wi-Fi/NetworkManager, controles DMI e temas de boot.
- **Performance & proteção contra OOM:**
  - **`zram` (`zstd`, `min(ram / 2, 4096)`, prioridade `100`)** + limite do `systemd-journald` (`RuntimeMaxUse=16M`, `SystemMaxUse=64M`).
  - `transparent_hugepage = madvise`, `vm.dirty_background_ratio = 5`, `vm.dirty_ratio = 15`, **cache persistente de shaders** (Mesa/NVIDIA 2 GB), `renice`/`ionice` da VM e `damon_stat` desativado (kernel 7.3+).
- **Monitor dinâmico & seletor de Hz:** detecta o conector DRM ativo em tempo de execução, lê as taxas via **EDID** + `swaymsg` e exporta **`REIMS_VGPU_WINDOW_REFRESH_RATE`** ao iniciar a VM.
- **Boot & desligamento estilo Mac:**
  - Boot Picker UEFI horizontal (**rEFInd**), tema **GRUB** e splash **Plymouth** com a identidade ReimsBox, mantendo o Windows no dual-boot.
  - Autoboot direto na VM (**3s** para cancelar e abrir **Painel Visual Kiosk**, **CLI `reimsbox`** ou **Bash**).
  - Desligamento automático do Debian ao encerrar pelo menu Apple (**5s** para cancelar).
- **Painel web & Kiosk (`reimsbox-panel`)**: 100% Python stdlib, offline, em `http://<IP>:8088` (HTTPS opcional em `:8443`). Detalhes em [Usando o Painel Web](#usando-o-painel-web).
- **CLI interativa (`reimsbox`)**: todas as funções principais no terminal, incluindo `reimsbox update`, `reimsbox repair` e `reimsbox panel`.
- **Apps macOS:** [ReimsBox Quick Control / Áudio](#apps-macos-barra-de-menus) e **ReimsBox Battery** na barra de menus (volume, EQ ao vivo, bateria, consumo em W, brilho e perfil térmico), além de guias/atalhos 1 clique para **Deskflow** e **LocalSend**.

</details>

---

## Hardware testado & benchmarks

| Dispositivo | GPU / Monitor | macOS | Destaques |
| --- | --- | --- | --- |
| **Samsung Galaxy Book2** (`i5-1235U`, 16 GB RAM, SSD SATA) | Intel Iris Xe · `1920×1080` | **Tahoe (26.7.5)** / Sequoia (15.8.5) | Uso diário fluido (próximo ao Ubuntu nativo), **gestos completos no Tahoe**, Wi-Fi/BT na VM, áudio SOF, brilho `Fn`, **ReimsBox Battery** na barra de menus |
| **Desktop** (ASUS, GPU dedicada RTX) | NVIDIA (`nvidia-open`) · `180 Hz` | **Tahoe (26)** @ **120 Hz** | **~93.518 Metal** · **~8.500 Multi-Core** (Geekbench) |

---

## Limitações conhecidas

| Item | Situação |
| --- | --- |
| **Gestos do trackpad** | **Funcionando no macOS 26 (Tahoe)** com Sway `1.10` + `reims-ctl >= 2027-01-01.3c16040` (scroll + inércia, swipe lateral, pinça/rotação e 3/4 dedos). No **macOS 15.8.5 (Sequoia)** apenas scroll de 2 dedos + inércia funcionam por enquanto — acompanhando upstream [`reims-vgpu#442`](https://github.com/steelbrain/reims-vgpu/issues/442). |
| **AirDrop** | Desativado pelo `reims-vgpu` enquanto o host usa a placa Wi-Fi Intel (`iwlmvm`); só funciona com o host no cabo. |
| **180 Hz no Tahoe** | O Tahoe oferece só `60 Hz` acima de certo limite no mesmo monitor em que o Sequoia pega `180 Hz` ([`reims-vgpu#252`](https://github.com/steelbrain/reims-vgpu/issues/252)). Use **`120 Hz`** no painel. |
| **Bateria nativa no macOS** | Sem *passthrough* ACPI (`BAT0`) ainda; o **ReimsBox Battery** cobre a lacuna. |

---

## Requisitos rápidos

| Item | Mínimo | Recomendado |
| --- | --- | --- |
| **CPU** | x86-64 com VT-x / SVM | 6+ núcleos / 12+ threads |
| **RAM** | 8 GB (4–5 GB para VM) | 16 GB+ (**10–12 GB** na VM + `zram` 4 GB) |
| **Disco** | 60 GB livres (SSD) | 120 GB+ livres (NVMe) |
| **GPU** | Intel / AMD / NVIDIA com Vulkan | AMD Radeon ou NVIDIA GTX 16+ / RTX |

---

## Segurança básica

- Na **ISO Live Visual**, você define usuário e senha no instalador. Na **ISO legada (netinst + preseed)**, o usuário padrão é **`reims` / senha `reims`** com **SSH ativo**: **troque a senha imediatamente** (`passwd`).
- O painel escuta na rede local em **HTTP (`:8088`)** por padrão para acesso local/VM, e **exige criação de senha ou PIN no primeiro acesso pela LAN** (e antes de ativar o **HTTPS `:8443`**). Em **Sistema → Segurança**, gerencie **usuário/senha**, limite de tentativas, *Logout All* e certificado TLS.

---

## Fluxo completo de instalação

### Passo 0 — Preparar a BIOS / UEFI
1. Ative a virtualização de hardware:
   - **Intel:** `Intel Virtualization Technology (VT-x)`
   - **AMD:** `SVM Mode`
2. **Se tiver placa NVIDIA:** desative o **Secure Boot** (senão o módulo NVIDIA não carrega).

---

### Opção A (Recomendada) — ISO Live Visual

1. Baixe a ISO em [Releases](https://github.com/LuizHenri16/reims-box/releases) e confira o hash com o `SHA256SUMS.txt`, **ou** gere a sua (Debian/Ubuntu ou WSL2, como root):
   ```bash
   sudo ./iso/build-live-iso.sh --out iso/reimsbox-live-debian13-amd64.iso
   # Opcional (instalação offline do motor):
   sudo ./iso/build-live-iso.sh --reims-tarball ~/reims-ctl-linux-x86_64.tar.gz
   ```
   Mais detalhes em [iso/README-ISO.md](iso/README-ISO.md).
2. Grave no pendrive com **Ventoy**, **balenaEtcher** ou **Rufus (modo DD)**.
3. No menu de boot, escolha **`Iniciar Instalador Visual ReimsBox`** (use **`Safe graphics / nomodeset`** se a tela ficar preta).
4. No instalador:
   1. Conecte ao Wi-Fi (ou use cabo).
   2. Escolha o disco e o modo: **Espaço vazio (Dual-Boot)**, **Disco inteiro** ou **Manual**.
   3. Defina usuário, senha e nome do computador.
   4. Escolha o macOS (**Sequoia** ou **Tahoe**) para ser preparado automaticamente.
   5. Revise o resumo e instale.
5. Reinicie: o serviço **`reims-firstboot`** roda o `install.sh` + `setup-all.sh` com checklist animada (log em `/var/log/reims-box-firstboot.log`). Depois do reboot final, o painel mostra o card **Auto-macOS** com o progresso da VM.

---

### Opção B — ISO legada (Debian netinst + preseed)

```bash
sudo apt-get update && sudo apt-get install -y xorriso curl
# Salve a ISO oficial Debian 13 (trixie) amd64 netinst em iso/debian-13-netinst-amd64.iso
chmod +x iso/build-iso.sh iso/reims-firstboot.sh
./iso/build-iso.sh
```
No menu, escolha **`Instalar ReimsBox (Debian 13 - escolher particao)`** e, no particionador **Manual**, formate só a partição do Linux como `ext4` em `/` (em dual-boot, **reuse** a EFI em `/boot/efi` **sem formatar**).

---

### Opção C — Debian 13 netinst manual

1. Instale o **Debian 13 (trixie) amd64 netinst** ([download](https://www.debian.org/distrib/netinst)), sem ambiente gráfico: deixe marcados só **`SSH server`** e **`standard system utilities`**.
2. Com seu usuário comum (não `root`):
   ```bash
   git clone https://github.com/LuizHenri16/reims-box.git ~/reims-box
   cd ~/reims-box
   chmod +x install.sh scripts/*.sh
   ./install.sh
   sudo reboot
   ```

> **Sem cabo Ethernet?** Use `./scripts/connect-wifi.sh "NOME_DA_REDE" "SENHA"`.

---

## Pós-instalação: criar e rodar sua VM macOS

### 1. Verificar o host
```bash
reims-ctl doctor
vulkaninfo --summary
```
Confirme kernel **7.2+** (o `trixie-backports` instala o `7.3+`), `/dev/kvm: usable`, `/dev/udmabuf: usable` e sua GPU no Vulkan.

*(Em PCs com **duas GPUs**, abra `reimsbox` → opção **`G`** ou **Diagnóstico & Logs → GPU Vulkan** no painel para fixar a placa dedicada.)*

### 2. Criar a VM macOS
> Se você instalou pela **ISO Live Visual**, a VM escolhida já é criada automaticamente.

- **CLI interativa:** `reimsbox` → **`3) Criar nova VM macOS`**.
- **Painel web:** aba **`Criar`**.
- **Script direto:**
  ```bash
  ~/reims-box/scripts/create-sequoia.sh --macos sequoia --cpus 6 --memory 10G --disk-size 80G
  ~/reims-box/scripts/create-sequoia.sh --macos tahoe   --cpus 6 --memory 10G --disk-size 80G
  ```

> **Dica de versão:** em **iGPU Intel (ex.: Iris Xe)**, prefira **Sequoia (15)**. Em **AMD Radeon / NVIDIA RTX**, **Sequoia** e **Tahoe** rodam muito bem.

> **Dica de RAM:** reserve ~3–4 GB para o Debian + buffers gráficos (`udmabuf`/Vulkan). Com **16 GB**, use **10–12 GB** na VM.

### 3. Instalar o macOS
1. Inicie a VM (`reimsbox` → `1`, painel web ou `~/reims-box/scripts/launch-vm.sh mac`).
2. No **Utilitário de Disco**, **NÃO apague** o disco `QEMU HARDDISK Media` de **~134 MB** (boot do OpenCore). Use o **`Macintosh HD`** (disco grande).
3. Depois da instalação, com a VM desligada: `reims-ctl eject mac` (também no modal **Editar** do painel).

### 4. Autoboot direto no macOS (opcional)
```bash
~/reims-box/scripts/enable-autostart.sh --vm mac      # ativa
~/reims-box/scripts/enable-autostart.sh --off         # desativa
~/reims-box/scripts/enable-autostart.sh --status      # estado atual
```

### 5. Sleep da tela (opcional)
```bash
~/reims-box/scripts/setup-screen-sleep.sh 10   # desliga a tela física após 10 min sem uso
```

---

## Usando o Painel Web

Acesse de qualquer celular ou PC na mesma rede em `http://<IP_DO_HOST>:8088` (ou `https://<IP_DO_HOST>:8443` com o HTTPS ativado). Para descobrir o IP: `hostname -I`.

- **Início:** CPU, RAM, disco, temperatura, sparkline, chips de saúde, **telemetria dedicada** (GPU NVIDIA/AMD/Intel, ventoinhas, sensores, frequência/governor, swap/zram) e **Bateria & Térmico** em notebooks (com consumo em W).
- **VMs:** iniciar/parar, editar **CPUs / RAM / resolução / `borderless`**, **Wi-Fi & Bluetooth na VM**, ejetar instalador, expandir disco, **snapshots** e VM padrão no boot.
- **Backup & Restore:** arquivo portátil único `.reimsbackup.tar.zst` com SHA-256, detecção de pendrive/HD externo, verificação de espaço e restauração segura.
- **Criar:** assistente para **Sequoia** e **Tahoe** com alerta de segurança de RAM em tempo real.
- **Áudio:** volume (`0–150%`), saída/perfil PipeWire, latência (`quantum`), **teclas `XF86Audio*` (macOS vs. PipeWire do host)**, **EQ 5 bandas ao vivo sem corte (`pw-cli`)** e **microfone** com supressão de ruído (WebRTC / RNNoise).
- **Apps:** catálogo para instalar **ReimsBox Quick Control / Áudio** e **ReimsBox Battery** na barra de menus do macOS, além de guias + liberação de porta em 1 clique para **Deskflow** e **LocalSend**.
- **Sistema:**
  - **Atualizar ReimsBox** (com **rollback** em 1 clique para a versão anterior) e **Reparar tudo**.
  - **Motor `reims-ctl`:** atualização Estável, Nightly ou compilando o Master.
  - **Rede & Wi-Fi** (`NetworkManager`) e **Acesso Rápido na Rede** (port-forward).
  - **Monitores** (preview interativo, Hz, escala, VRR) e **GPU Vulkan**.
  - **Segurança:** HTTPS, usuário/senha.
- **Logs:** `reims-ctl doctor`, `vulkaninfo`, USB e console ao vivo.

> No celular, use **"Adicionar à tela inicial"** para abrir como app (PWA).

---

### Apps macOS (barra de menus)

Utilitários nativos leves em Swift (`~/Applications/*.app`, zero dependências externas, servidos direto pelo painel na aba **`Apps`**):

- **ReimsBox Quick Control (`ReimsBoxQuickControl.app`, desktop & notebook):** controle rápido de volume do host (`0–150%`), mudo, saída de áudio PipeWire, presets de **EQ 5 bandas ao vivo** (incluindo seus presets customizados), brilho e perfil térmico.
  - `curl -fsSL http://<IP>:8088/api/apps/quickcontrol/install.sh | bash`
- **ReimsBox Battery (`ReimsBoxBattery.app`, notebook):** ícone + `%` na barra de menus, **consumo/carga em W** (**Mostrar W na barra**), saúde (%), RPM da ventoinha, slider de brilho, limite de carga e perfil térmico (se oculta automaticamente em desktops sem bateria).
  - `curl -fsSL http://<IP>:8088/api/apps/battery/install.sh | bash`

---

## Solução de problemas rápida

- **Algo saiu errado (áudio, Wi-Fi, monitor, permissões, boot):** `reimsbox repair`.
- **Wi-Fi sumiu / `wlo1` "não disponível" no NetworkManager:** `~/reims-box/scripts/enable-wifi-nm.sh --yes` e reinicie.
- **Tela preta ou resolução errada:** `~/reims-box/scripts/configure-display.sh --apply-hz` e confira `borderless = true` no `vm.toml`.
- **Brilho `Fn` sem efeito:** `~/reims-box/scripts/enable-laptop-controls.sh` (libera `/sys/class/backlight` para o grupo `video`) e faça logout/login.
- **Pequeno delay no áudio:** ajuste `128 / 256 / 512 / 1024` na aba **Áudio**.
- **Sem som ou mudo abaixo de ~55%:** `reimsbox repair` (sobe os mixers ALSA para `100% unmute`).
- **Esqueci o PIN/senha do painel** (remove o `panel-auth.json`): `reimsbox --clear-pin && sudo systemctl restart reims-panel`.

---

## Estrutura do projeto

```text
├── install.sh                    # Instalador completo (Intel/AMD/NVIDIA + kernel 7.3+ + Sway + painel + reims-ctl)
├── macos/
│   ├── ReimsBattery.swift        # App macOS (bateria, W, brilho, limite de carga, perfil termico)
│   ├── ReimsQuickControl.swift   # App macOS (volume PipeWire, saida, EQ ao vivo, brilho, perfil termico)
│   ├── install-battery-menubar.sh
│   └── install-quickcontrol-menubar.sh
├── panel/
│   ├── app.py                    # Servidor HTTP/HTTPS e roteador da API (Python stdlib, offline)
│   ├── paths.py                  # Caminhos ~/.config/reims-box (migracao automatica de reims-book)
│   ├── vm.py                     # VMs, vm.toml, snapshots, onboarding Auto-macOS e seguranca de RAM
│   ├── display.py                # Brilho, EDID/DRM e multi-monitor Sway / wlr-randr
│   ├── audio.py                  # PipeWire, EQ 5 bandas ao vivo (pw-cli), teclas de volume e mic
│   ├── network.py                # Wi-Fi (nmcli), Wireless/BT na VM e Port-Forward em 1 clique
│   ├── system.py                 # Terminal, saude, bateria/termico, Apps, reims-ctl e rollback
│   ├── backup.py                 # Backup/restore portavel de VMs (.reimsbackup)
│   ├── security.py               # HTTPS :8443, usuario/senha, protecao LAN, rate-limit, headers
│   ├── telemetry.py              # Telemetria de GPU, ventoinhas, sensores e CPU
│   ├── reims-panel.service       # Service systemd do painel
│   └── static/                   # Interface Tahoe Liquid Glass (index.html, style.css, app.js)
├── scripts/
│   ├── lib-sudo.sh               # Helper compartilhado de privilegios sudo e keepalive
│   ├── lib-paths.sh              # Padronizacao de caminhos reims-box com fallback reims-book
│   ├── setup-all.sh              # Setup/reparo unificado e idempotente ('reimsbox repair')
│   ├── reimsbox-cli.py           # CLI interativa (comando global 'reimsbox')
│   ├── update.sh                 # Atualizador do ReimsBox e do motor reims-ctl
│   ├── lib-session.sh            # Base compartilhada (Sway/labwc, Wayland SDL, shader cache)
│   ├── launch-vm.sh              # Abre a VM no Sway (multi-GPU, baixa latencia)
│   ├── run-vm-session.sh         # Sessao da VM: energia, Hz, sleep de tela e log
│   ├── configure-display.sh      # Monitores: DRM/EDID, Hz, escala, VRR, multi-monitor
│   ├── setup-screen-sleep.sh     # Tempo para desligar a tela (swayidle)
│   ├── brightness-control.sh     # Brilho via /sys/class/backlight (teclas Fn)
│   ├── launch-panel.sh           # Painel Visual fullscreen (WebKitGTK Kiosk)
│   ├── run-panel-session.sh      # Sessao Wayland do painel kiosk
│   ├── panel-kiosk.py            # Janela kiosk WebKitGTK
│   ├── apply-host-tuning.sh      # sysctl, zram, THP, journald, damon_stat
│   ├── enable-autostart.sh       # Autoboot da VM + Auto-CLI + desligamento sincronizado
│   ├── enable-laptop-controls.sh # Bateria, perfil termico, brilho e cpufreq
│   ├── enable-wifi-nm.sh         # Migra Wi-Fi do ifupdown para NetworkManager + Polkit
│   ├── enable-port-forward.sh    # Port-forward da VM (Deskflow, LocalSend, SMB)
│   ├── fix-audio-touchpad.sh     # Audio SOF + touchpad + grupo input
│   ├── install-grub-theme.sh     # Tema GRUB ReimsBox
│   ├── install-refind-theme.sh   # Boot Picker UEFI (rEFInd)
│   ├── generate-refind-assets.py # Icones/fundo PNG do rEFInd (stdlib pura)
│   ├── install-plymouth-theme.sh # Splash Plymouth ReimsBox
│   ├── create-sequoia.sh         # Cria VMs Sequoia/Tahoe
│   └── connect-wifi.sh           # Wi-Fi via nmcli
├── iso/
│   ├── build-live-iso.sh         # Gera a ISO Live Visual (debootstrap + Sway + WebKitGTK)
│   ├── live-installer/           # Instalador visual (disk_planner, installer_exec, server, static/)
│   ├── build-iso.sh              # ISO legada (Debian netinst + preseed)
│   ├── preseed.cfg               # Preseed da ISO legada
│   ├── reims-firstboot.sh        # First-boot animado com checkpoints
│   ├── reims-firstboot.service   # Service systemd do primeiro boot
│   ├── reims-installer-assets.py # Assets visuais (GRUB/Plymouth/GTK)
│   ├── SHA256SUMS.txt            # Hash da ISO publicada
│   └── README-ISO.md             # Guia da ISO
├── tests/                        # Testes unitarios (painel e instalador)
├── assets/                       # Logo, banner e diagramas
├── CHANGELOG.md
└── README.md
```

---

## Créditos e base tecnológica

Construído em cima do ecossistema aberto **[`steelbrain/reims-vgpu`](https://github.com/steelbrain/reims-vgpu)** (licenciado sob `GPL-2.0-or-later OR LGPL-3.0-or-later`), **QEMU/KVM**, **PipeWire**, **Sway**, **`labwc`**, **WebKitGTK** e **Debian 13**.

---

## Licença

Este projeto é distribuído sob a licença **[GNU GPL v3.0 ou posterior](LICENSE)** (`GPL-3.0-or-later`).

> **Nota:** o repositório e a ISO do **ReimsBox** não incluem nenhum software proprietário da Apple nem copiam código do `reims-vgpu`: os componentes de terceiros são obtidos diretamente de seus repositórios oficiais durante a instalação.
