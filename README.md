<p align="center">
  <img src="assets/banner.svg" alt="ReimsBox — macOS VM Appliance" width="100%" />
</p>

# ReimsBox — Appliance leve Debian 13 para VMs macOS

Transforme qualquer **desktop ou notebook x86-64** (**Intel**, **AMD Radeon** ou **NVIDIA RTX / GTX 16+**) em um host ultraleve dedicado a VMs **macOS Sequoia (15)** e **Tahoe (26)** usando **Debian 13 + Kernel 7.3+ + KVM + `reims-vgpu` (`reims-ctl`)**.

> Sem GNOME/KDE pesado: o Debian consome ~500 MB em *idle* e sobe a VM em tela cheia via **`labwc -S`**, com áudio **PipeWire (baixa latência)**, **`tap-to-click`** no touchpad, **CLI interativa (`reimsbox`)**, **painel web mobile** e **tema GRUB próprio**.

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

- **Detecção automática de GPU** em `install.sh`:
  - **Intel:** `intel-media-va-driver` + `firmware-sof-signed` (áudio 12ª geração+).
  - **AMD Radeon:** `firmware-amd-graphics`.
  - **NVIDIA:** `linux-headers-amd64` + repositório oficial NVIDIA (`debian13/cuda-keyring`) com **`nvidia-open` (`580+/590+`)** compatível com kernel **`7.3+`** (com checagem de **Secure Boot**).
- **Multi-GPU (`VK_ICD_FILENAMES` / `VK_DRIVER_FILES`):** escolha qual GPU o macOS usa (ideal para PCs com vídeo integrado + placa dedicada, como Ryzen 5 5600G + RTX 4060).
- **First-boot animado & setup unificado (`scripts/setup-all.sh`):**
  - Tema GRUB aplicado já no **`preseed`** (antes do 1º reboot).
  - Checklist animada no primeiro boot (spinner, tempo por etapa, `[✓]` / `[!]` / `[✗]` e *checkpoints* em `/var/lib/reimsbox/stages/`, evitando loops).
  - Comando único **`reimsbox repair`** (e botão **Reparar tudo** no painel) para reaplicar tuning, áudio ALSA/PipeWire, monitor, Wi-Fi/NetworkManager, controles DMI e GRUB.
- **Performance & proteção contra OOM:**
  - **`zram` (`zstd`, `min(ram / 2, 4096)`, prioridade `100`)** + limite do `systemd-journald` (`RuntimeMaxUse=16M`, `SystemMaxUse=64M`).
  - `transparent_hugepage = madvise`, `vm.dirty_background_ratio = 5`, `vm.dirty_ratio = 15`, **cache persistente de shaders** (Mesa/NVIDIA 2 GB) e **governor `performance`** automático enquanto a VM está rodando (com `renice`/`ionice`).
- **Monitor dinâmico & seletor de Hz:**
  - Detecta o conector DRM ativo (`connected`) em **tempo de execução** (notebook ou desktop) e lê as taxas suportadas via **EDID** (mesmo sem Wayland ativo) + **`wlr-randr`**.
  - Exporta **`REIMS_VGPU_WINDOW_REFRESH_RATE`** automaticamente ao iniciar a VM.
- **Boot & desligamento estilo Mac:**
  - Autoboot direto na VM (**3s** para cancelar no boot e abrir **Painel Visual Kiosk**, **CLI `reimsbox`** ou **Bash**).
  - Desligamento automático do Debian ao encerrar pelo menu Apple (**5s** para cancelar).
  - `labwc -S` + `run-vm-session.sh` segurando a sessão viva até o macOS realmente encerrar.
- **Painel web mobile & Kiosk (`reimsbox-panel`)** (`http://<IP>:8088`, 100% Python stdlib, offline):
  - **Início:** grade de telemetria ao vivo (**CPU**, **RAM**, **Disco**, **Temp**), sparkline com linhas de referência, chips de saúde (`Kernel`, `KVM`, `udmabuf`, `Vulkan`, `PipeWire`, `zram`, `NM`), modelo real via **DMI** e card **Bateria & Térmico** (exibido automaticamente em notebooks).
  - **VMs:** iniciar/parar, editar **CPUs**, **RAM (`memory_mib`)**, **resolução**, **`borderless`**, **ejetar instalador**, **expandir disco (`qemu-img resize`)**, **snapshots (`qemu-img snapshot`)** e **definir VM padrão no boot**.
  - **Áudio & Microfone:** volume (`0–150%`), mudo, saída/perfil PipeWire, latência (`quantum`), **EQ 5 bandas** com presets prontos/personalizados e **supressão de ruído no microfone** (WebRTC nativo / RNNoise LADSPA).
  - **Apps (catálogo offline para macOS):** instala/atualiza utilitários nativos pela rede local — já trazendo o **[ReimsBox Battery](#reimsbox-battery-barra-de-menus-do-macos)**.
  - **Sistema:** **Atualizar ReimsBox** (com auto-bootstrap Git em instalações via ISO), **Reparar tudo**, **Rede & Wi-Fi (`NetworkManager`)**, **Monitor & Taxa de Atualização (Hz)**, **GPU Vulkan (multi-GPU)**, modo de boot e **PIN opcional** (PBKDF2-HMAC-SHA256).
- **CLI interativa (`reimsbox`)**: todas as funções principais no terminal, incluindo `reimsbox update`, `reimsbox repair` e `reimsbox panel`.
- **Tema GRUB & splash Plymouth ReimsBox**: minimalista (grafite + menta + âmbar), mantendo o Windows no dual-boot (`os-prober`).

</details>

---

## Hardware testado & benchmarks

| Dispositivo | GPU / Monitor | macOS | Destaques |
| --- | --- | --- | --- |
| **Samsung Galaxy Book2** (`i5-1235U`, 16 GB RAM) | Intel Iris Xe · `1920×1080` | **Sequoia (15.8.5)** | Uso diário fluido, áudio SOF, `zram` 4 GB, **ReimsBox Battery** na barra de menus |
| **Desktop** (ASUS, GPU dedicada RTX) | NVIDIA (`nvidia-open`) · `180 Hz` | **Tahoe (26)** @ **120 Hz** | **~93.518 Metal** · **~8.500 Multi-Core** (Geekbench) |

> **Nota (180 Hz no macOS Tahoe):** existe uma limitação conhecida upstream no `reims-vgpu` ([issue #252](https://github.com/steelbrain/reims-vgpu/issues/252)) em que o **Tahoe** oferece apenas `60 Hz` acima de certo limite no mesmo monitor em que o **Sequoia** pega `180 Hz`. No painel, selecionar **`120 Hz`** entrega ótima fluidez no Tahoe sem *stutter*.

---

## Requisitos rápidos

| Item | Mínimo | Recomendado |
| --- | --- | --- |
| **CPU** | x86-64 com VT-x / SVM | 6+ núcleos / 12+ threads |
| **RAM** | 8 GB (4–5 GB para VM) | 16 GB+ (**10 GB** na VM + `zram` 4 GB) |
| **Disco** | 60 GB livres (SSD) | 120 GB+ livres (NVMe) |
| **GPU** | Intel / AMD / NVIDIA com Vulkan | AMD Radeon ou NVIDIA GTX 16+ / RTX |

---

## Segurança básica

- A ISO configura o usuário padrão **`reims` / senha `reims`** com **SSH ativo** — **troque a senha imediatamente** após o primeiro boot (`passwd`).
- O painel web (`:8088`) roda em **HTTP na rede local**: use apenas em LAN confiável e ative um **PIN** na aba **Sistema → Segurança**.

---

## Fluxo completo de instalação

### Passo 0 — Preparar a BIOS / UEFI
1. Ative a virtualização de hardware:
   - **Intel:** `Intel Virtualization Technology (VT-x)`
   - **AMD:** `SVM Mode`
2. **Se tiver placa NVIDIA:** desative o **Secure Boot** (senão o módulo proprietário NVIDIA não carrega).

---

### Opção A (Recomendada) — Instalar usando a ISO do ReimsBox

1. Gere a ISO (em Linux ou WSL2 com `xorriso` e `curl`):
   ```bash
   sudo apt-get update && sudo apt-get install -y xorriso curl
   # Salve a ISO oficial Debian 13 (trixie) amd64 netinst em iso/debian-13-netinst-amd64.iso
   chmod +x iso/build-iso.sh iso/reims-firstboot.sh
   ./iso/build-iso.sh
   ```
   A imagem final sai em `iso/reimsbox-debian13-amd64.iso` (veja mais em [iso/README-ISO.md](iso/README-ISO.md)).
2. Grave no pendrive com **Ventoy** ou **Rufus (modo DD)**.
3. No menu de boot, escolha: **`Instalar ReimsBox (Debian 13 - escolher particao)`**.
4. O instalador configura idioma, rede e usuário automaticamente (`reims` / senha `reims`) e **sempre abre o particionador manual** para você escolher apenas a partição desejada:
   - Escolha **`Manual`**.
   - Selecione a partição vazia (ou `ESPAÇO LIVRE`) → **Formatar como `ext4`** → Ponto de montagem: **`/`**.
   - **Em dual-boot com Windows:** **reuse** a partição EFI (FAT32) existente em `/boot/efi` (**não formate** a EFI!).
   - Confirme gravar apenas a partição escolhida.
5. Conecte na internet (cabo Ethernet recomendado) e dê o primeiro boot: o serviço **`reims-firstboot`** roda automaticamente o `install.sh` (pode acompanhar com `tail -f /var/log/reims-book-firstboot.log`).
6. Ao terminar:
   ```bash
   passwd        # troque a senha padrão "reims"
   sudo reboot   # carrega kernel 7.3+, drivers e grupos
   ```

---

### Opção B — Instalar Debian 13 netinst manual

1. Baixe a ISO oficial **Debian 13 (trixie) amd64 netinst** em <https://www.debian.org/distrib/netinst>.
2. Grave no pendrive (Ventoy/Rufus modo DD) e faça o boot.
3. No **particionador**, escolha **`Manual`** (formate apenas a partição do Linux como `ext4` em `/` e reuse `/boot/efi` sem formatar se estiver em dual-boot).
4. Na tela **Seleção de software (`tasksel`)**:
   - **Desmarque** qualquer ambiente gráfico (GNOME/KDE/XFCE/Debian desktop).
   - **Deixe marcados** apenas **`SSH server`** e **`standard system utilities`**.
5. Reinicie, faça login com seu usuário comum (não use `root`) e copie/clone este repositório:
   ```bash
   git clone https://github.com/LuizHenri16/reims-box.git ~/reims-book
   cd ~/reims-book
   chmod +x install.sh scripts/*.sh
   ./install.sh
   sudo reboot
   ```

> **Sem cabo Ethernet?** Após o primeiro boot, use `./scripts/connect-wifi.sh "NOME_DA_REDE" "SENHA"`.

---

## Pós-instalação: criar e rodar sua VM macOS

### 1. Verificar o host
```bash
reims-ctl doctor
vulkaninfo --summary
```
Confirme que `kernel` está em **7.2+** (Debian `trixie-backports` instala o `7.3+`), `/dev/kvm: usable`, `/dev/udmabuf: usable` e que a sua GPU principal aparece no Vulkan.

*(Em PCs com **duas GPUs**, como Ryzen 5 5600G + RTX 4060, abra `reimsbox` → opção **`G`** ou acesse **Diagnóstico & Logs → GPU Vulkan** no painel para fixar a placa dedicada.)*

### 2. Criar a VM macOS
Você pode criar de **três formas**:
- **CLI interativa:** digite `reimsbox` → opção **`3) Criar nova VM macOS`**.
- **Painel web (celular/PC):** abra `http://<IP_DO_HOST>:8088` → aba **`Criar`**.
- **Script direto:**
  ```bash
  ~/reims-book/scripts/create-sequoia.sh --macos sequoia --cpus 6 --memory 10G --disk-size 80G
  # ou para Tahoe:
  ~/reims-book/scripts/create-sequoia.sh --macos tahoe --cpus 6 --memory 10G --disk-size 80G
  ```

> **Dica de versão:** em **iGPU Intel (ex.: Iris Xe)**, prefira **macOS Sequoia (15)** pela fluidez. Em **GPUs dedicadas (AMD Radeon / NVIDIA RTX)**, **Sequoia (15)** e **Tahoe (26)** rodam muito bem.

> **Dica de RAM:** reserve ~2.5–3 GB para o Debian + buffers gráficos (`udmabuf`/Vulkan). Em um notebook com **16 GB**, **`10 GB` (`10240 MiB`)** costuma ser o ponto ideal.

### 3. Instalar o macOS
1. Inicie a VM pela CLI (`reimsbox` → `1`), pelo painel web ou com:
   ```bash
   ~/reims-book/scripts/launch-vm.sh mac
   ```
2. No **Utilitário de Disco** do instalador:
   - **NÃO apague** o disco `QEMU HARDDISK Media` de **~134 MB** (ele é o boot do OpenCore!).
   - Selecione **`Macintosh HD`** (o disco grande) → se já estiver em **APFS**, basta fechar o Utilitário de Disco e avançar para instalar o macOS.
3. Depois que a instalação terminar e cair na área de trabalho, **ejete o instalador** (com a VM desligada):
   ```bash
   reims-ctl eject mac
   ```
   *(Também disponível no modal **Editar** do painel web e na CLI `reimsbox` → opção `6`.)*

### 4. Ativar autoboot direto no macOS (opcional)
```bash
~/reims-book/scripts/enable-autostart.sh --vm mac
```
- Ao ligar o PC/notebook: contagem de **3s** (aperte qualquer tecla para cancelar e abrir a CLI **`reimsbox`**).
- Ao desligar pelo **menu Apple** dentro do macOS: contagem de **5s** (aperte qualquer tecla para ficar no Debian) e depois o host desliga junto!
- Controles rápidos:
  - `~/reims-book/scripts/enable-autostart.sh --off` (desativa autoboot)
  - `~/reims-book/scripts/enable-autostart.sh --cli-off` (cancela abertura automática da CLI)
  - `~/reims-book/scripts/enable-autostart.sh --cli-on` (reativa abertura automática da CLI)
  - `~/reims-book/scripts/enable-autostart.sh --status` (mostra o estado atual)

---

## Usando o Painel Web Mobile

Acesse de qualquer celular ou PC na mesma rede:
```text
http://<IP_DO_HOST>:8088
```
*(Para descobrir o IP: `hostname -I` no terminal/SSH, ou procure `reimsbox` no roteador.)*

- **Início:** métricas ao vivo (CPU, RAM, disco, **temperatura**, **bateria** e **perfil térmico** em notebooks), grade de telemetria, sparkline, chips de saúde, toggles **Autostart** / **Auto-CLI** e energia do host.
- **VMs:** iniciar/parar, editar **CPUs / RAM / resolução / `borderless`**, **ejetar instalador**, **expandir disco (`qemu-img resize`)**, **snapshots (`qemu-img snapshot`)** e **definir VM padrão no boot**.
- **Criar:** assistente com sliders para **Sequoia** e **Tahoe**.
- **Áudio:** volume (`0–150%`), mudo, saída/perfil PipeWire, latência (`quantum`), **EQ 5 bandas** com presets prontos/personalizados e **microfone** com supressão de ruído (WebRTC / RNNoise).
- **Apps:** catálogo offline na rede local para instalar ou atualizar utilitários macOS dentro da VM (ex.: **ReimsBox Battery**).
- **Sistema:** **Atualizar ReimsBox**, **Reparar tudo**, **Wi-Fi (`NetworkManager`)**, **Monitor & Taxa de Atualização (Hz)**, **GPU Vulkan (multi-GPU)**, modo de boot e **PIN opcional**.
- **Logs:** `reims-ctl doctor`, `vulkaninfo`, USB e console ao vivo.

> No celular, use **"Adicionar à tela inicial"** no navegador para abrir como app (PWA).

---

### ReimsBox Battery (barra de menus do macOS)

Como o `reims-vgpu` ainda não faz *passthrough* nativo de bateria ACPI (`BAT0`) para o macOS, o ReimsBox inclui um app nativo leve em Swift (`~/Applications/ReimsBoxBattery.app`, ~101 KB):

- Exibe **ícone SF Symbols + `%`** da bateria real do notebook na barra de menus do macOS (com raio quando na tomada/carregando).
- Ao clicar: mostra status, **saúde (%)**, RPM da ventoinha, troca de **limite de carga (`80%` / `85%` / `100%`)**, troca de **perfil térmico** e atalho para **Abrir Painel Web**.
- **Se oculta automaticamente** em desktops sem bateria.
- **Como instalar:** abra o painel web → aba **`Apps`** → **Copiar comando** e cole no Terminal dentro da VM macOS (`curl -fsSL http://<IP>:8088/api/apps/battery/install.sh | bash`).

---

## Solução de problemas rápida

- **Algo saiu errado (áudio, Wi-Fi, monitor, permissões ou GRUB):** rode o reparo unificado no terminal:
  ```bash
  reimsbox repair
  ```
- **Tela preta ou janela fora da resolução do monitor:** rode `./scripts/configure-display.sh --write-rc` (ele detecta o conector DRM `connected` real) e confira `borderless = true` no `vm.toml`.
- **Instalação via ISO diz que não é clone Git ao atualizar:** o `scripts/update.sh` atual já inicializa o `.git` automaticamente na primeira atualização (`reimsbox update`).
- **Pequeno delay no áudio:** o `install.sh` configura `quantum = 256` em `~/.config/pipewire/pipewire.conf.d/10-reimsbox-lowlatency.conf`. Você pode ajustar `128 / 256 / 512 / 1024` direto na aba **Áudio** do painel.
- **Sem som ou mudo abaixo de ~55%:** rode `reimsbox repair` (sobe os mixers ALSA de **todas** as placas para `100% unmute` e salva com `alsactl store`).
- **Esqueci o PIN do painel web:**
  ```bash
  reimsbox --clear-pin && sudo systemctl restart reims-panel
  ```
- **Controle de bateria / perfil térmico sem permissão:** rode `./scripts/enable-laptop-controls.sh`.

---

## Estrutura do projeto

```text
├── install.sh                    # Instalador completo (Intel/AMD/NVIDIA + kernel 7.3+ + painel + setup-all)
├── macos/
│   ├── ReimsBattery.swift        # App nativo macOS (barra de menus: bateria, saude, limite, perfil termico)
│   └── install-battery-menubar.sh # Compila, assina (ad-hoc) e cria LaunchAgent no macOS
├── panel/
│   ├── app.py                    # Painel web/API (Python stdlib, offline, porta 8088)
│   ├── reims-panel.service       # Service systemd do painel
│   └── static/                   # Interface web (index.html, style.css, app.js)
├── scripts/
│   ├── setup-all.sh              # Setup/reparo unificado e idempotente ('reimsbox repair')
│   ├── reimsbox-cli.py           # CLI interativa (comando global 'reimsbox')
│   ├── update.sh                 # Atualizador via Git (com auto-bootstrap em ISOs)
│   ├── lib-session.sh            # Base compartilhada (Wayland, XCURSOR, shader cache GPU)
│   ├── configure-display.sh      # Deteccao DRM/EDID, labwc/rc.xml e aplicacao de Hz (wlr-randr)
│   ├── launch-vm.sh              # Abre VM via labwc -S (multi-GPU, baixa latencia, shader cache)
│   ├── run-vm-session.sh         # Mantem sessao viva, governor performance, Hz e log persistente
│   ├── launch-panel.sh           # Abre Painel Visual fullscreen (WebKitGTK Kiosk)
│   ├── run-panel-session.sh      # Wrapper de sessao Wayland para o painel kiosk
│   ├── panel-kiosk.py            # Janela fullscreen WebKitGTK (handoff direto para a VM)
│   ├── apply-host-tuning.sh      # sysctl (KVM/I/O), zram (zstd), THP madvise e limite do journald
│   ├── enable-autostart.sh       # Autoboot da VM + Auto-CLI + desligamento sincronizado
│   ├── enable-laptop-controls.sh # Controles de bateria/perfil termico (com deteccao DMI)
│   ├── enable-wifi-nm.sh         # Migra Wi-Fi do ifupdown para NetworkManager + Polkit
│   ├── fix-audio-touchpad.sh     # Correcao rapida de audio SOF + tap-to-click
│   ├── install-grub-theme.sh     # Tema GRUB ReimsBox (Python stdlib, sem Pillow)
│   ├── install-refind-theme.sh   # Boot Picker horizontal UEFI (rEFInd: ReimsBox + Windows + Ubuntu + Linux)
│   ├── generate-refind-assets.py # Gerador de icones/fundo PNG do rEFInd (stdlib pura)
│   ├── install-plymouth-theme.sh # Splash Plymouth ReimsBox
│   ├── create-sequoia.sh         # Atalho CLI para criar VMs sequoia/tahoe
│   └── connect-wifi.sh           # Atalho CLI para Wi-Fi via nmcli
├── iso/
│   ├── build-iso.sh              # Remasteriza Debian 13 netinst com xorriso
│   ├── preseed.cfg               # Instalacao semiautomatica + tema GRUB + particionamento MANUAL
│   ├── reims-firstboot.sh        # First-boot animado com checkpoints e log em arquivo
│   ├── reims-firstboot.service   # Service systemd do primeiro boot
│   ├── reims-installer-assets.py # Gerador de assets visuais (GRUB/Plymouth/GTK)
│   └── README-ISO.md             # Guia especifico da ISO
├── CHANGELOG.md
└── README.md
```

---

## Créditos e base tecnológica

Construído em cima do ecossistema aberto **[`steelbrain/reims-vgpu`](https://github.com/steelbrain/reims-vgpu)** (licenciado sob `GPL-2.0-or-later OR LGPL-3.0-or-later`), **QEMU/KVM**, **PipeWire**, **`labwc`** e **Debian 13**.

---

## Licença

Este projeto é distribuído sob a licença **[GNU GPL v3.0 ou posterior](LICENSE)** (`GPL-3.0-or-later`).

> **Nota:** o repositório e a ISO do **ReimsBox** não incluem nenhum software proprietário da Apple nem copiam código do `reims-vgpu` — os componentes de terceiros são obtidos diretamente de seus respectivos repositórios oficiais durante a instalação.
