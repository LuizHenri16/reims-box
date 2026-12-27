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

- **Detecção automática de GPU** em `install.sh`:
  - **Intel:** `intel-media-va-driver` + `firmware-sof-signed` (áudio 12ª geração+).
  - **AMD Radeon:** `firmware-amd-graphics`.
  - **NVIDIA:** `linux-headers-amd64` + `nvidia-driver` + `nvidia-vulkan-icd` (com checagem de **Secure Boot**).
- **Multi-GPU (`VK_ICD_FILENAMES` / `VK_DRIVER_FILES`):** escolha qual GPU o macOS usa (ideal para PCs com vídeo integrado + placa dedicada, como Ryzen 5 5600G + RTX 4060).
- **Boot & desligamento estilo Mac:**
  - Autoboot direto na VM (**3s** para cancelar no boot e abrir a CLI **`reimsbox`**).
  - Desligamento automático do Debian ao encerrar pelo menu Apple (**5s** para cancelar).
  - `labwc -S` + `run-vm-session.sh` segurando a sessão viva até o macOS realmente encerrar.
- **Painel web mobile** (`http://<IP>:8088`, 100% Python stdlib, offline):
  - Dashboard de CPU, RAM, disco, carga, **temperatura CPU/GPU** e recomendação automática de hardware.
  - **Bateria & Térmico** (exibido automaticamente apenas em notebooks): `%`, saúde, **limite de carga (`80%` / `85%` / `100%`)** e **perfil térmico (`Silencioso` / `Balanceado` / `Performance`)**.
  - Cards por VM: iniciar/parar, editar **CPUs**, **RAM (`memory_mib`)**, **resolução**, **`borderless`**, **ejetar instalador**, **expandir disco (`qemu-img resize`)**, **snapshots (`qemu-img snapshot`)** e **definir VM padrão no boot**.
  - Aba **Áudio & Equalizador** (PipeWire / `pactl`): volume, mudo, saída/perfil, **EQ 5 bandas** nativo com presets prontos (`Flat`, `Notebook`, `Graves`, `Voz`, `Cinema`) e **presets personalizados**.
  - **PIN opcional** (PBKDF2-HMAC-SHA256) com recuperação via `reimsbox --clear-pin`.
- **CLI interativa (`reimsbox`)**: todas as funções principais no terminal, com toggle de **Autoboot** e **Auto-CLI**.
- **Tema GRUB ReimsBox**: minimalista (grafite + menta + âmbar), mantendo o Windows no dual-boot (`os-prober`).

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

- **Início:** métricas ao vivo (CPU, RAM, disco, **temperatura**, **bateria** e **perfil térmico** em notebooks), toggles **Autostart** / **Auto-CLI** e energia do host.
- **VMs:** iniciar/parar, editar **CPUs / RAM / resolução / `borderless`**, **ejetar instalador**, **expandir disco (`qemu-img resize`)**, **snapshots (`qemu-img snapshot`)** e **definir VM padrão no boot**.
- **Criar:** assistente com sliders para **Sequoia** e **Tahoe**.
- **Áudio:** volume (`0–150%`), mudo, troca de saída/perfil PipeWire, **EQ 5 bandas** com presets prontos e **presets personalizados**.
- **Logs:** `reims-ctl doctor`, `vulkaninfo`, seletor de **GPU Vulkan (multi-GPU)** e **PIN opcional** do painel.

> No celular, use **"Adicionar à tela inicial"** no navegador para abrir como app.

---

## Solução de problemas rápida

- **Tela preta ou janela fora de `1920x1080`:** confira `~/.config/labwc/rc.xml` (`MoveTo 0,0` + `ResizeTo WxH`) e `borderless = true` no `vm.toml`.
- **Pequeno delay no áudio:** o `install.sh` configura `~/.config/pipewire/pipewire.conf.d/10-reimsbox-lowlatency.conf` (`quantum = 256`). Se houver estalos, suba para `512` e rode `systemctl --user restart pipewire pipewire-pulse wireplumber`.
- **Sem som em notebook Intel 12ª geração+:** rode `./scripts/fix-audio-touchpad.sh` (instala `firmware-sof-signed` e `pulseaudio-utils`) e reinicie.
- **Esqueci o PIN do painel web:**
  ```bash
  reimsbox --clear-pin && sudo systemctl restart reims-panel
  ```
- **Controle de bateria / perfil térmico sem permissão:** rode `./scripts/enable-laptop-controls.sh`.

---

## Estrutura do projeto

```text
├── install.sh                    # Instalador completo (Intel/AMD/NVIDIA + audio + labwc + painel + GRUB)
├── panel/
│   ├── app.py                    # Painel web mobile (Python stdlib, offline)
│   └── reims-panel.service       # Service systemd do painel (porta 8088)
├── scripts/
│   ├── reimsbox-cli.py           # CLI interativa (comando global 'reimsbox')
│   ├── launch-vm.sh              # Abre VM via labwc -S (suporta VK_ICD_FILENAMES e baixa latencia)
│   ├── run-vm-session.sh         # Mantem sessao Wayland viva enquanto o QEMU estiver rodando
│   ├── enable-autostart.sh       # Autoboot da VM + Auto-CLI + desligamento sincronizado
│   ├── enable-laptop-controls.sh # samsung_galaxybook + permissoes bateria/perfil termico
│   ├── fix-audio-touchpad.sh     # Correcao rapida de audio SOF + tap-to-click
│   ├── install-grub-theme.sh     # Tema GRUB ReimsBox (Python stdlib, sem Pillow)
│   ├── create-sequoia.sh         # Atalho CLI para criar VMs sequoia/tahoe
│   └── connect-wifi.sh           # Atalho CLI para Wi-Fi via nmcli
├── iso/
│   ├── build-iso.sh              # Remasteriza Debian 13 netinst com xorriso
│   ├── preseed.cfg               # Instalacao semiautomatica com particionamento MANUAL
│   ├── reims-firstboot.sh        # Executa install.sh no primeiro boot com rede
│   ├── reims-firstboot.service   # Service systemd do primeiro boot
│   └── README-ISO.md             # Guia especifico da ISO
├── CHANGELOG.md
└── README.md
```

---

## Créditos e base tecnológica

Construído em cima do ecossistema aberto **`reims-vgpu`** (`steelbrain/reims-vgpu`, licenciado sob `GPL-2.0-or-later OR LGPL-3.0-or-later`), **QEMU/KVM**, **PipeWire**, **`labwc`** e **Debian 13**.

---

## Licença

Este projeto é distribuído sob a licença **[GNU GPL v3.0 ou posterior](LICENSE)** (`GPL-3.0-or-later`).

> **Nota:** o repositório e a ISO do **ReimsBox** não incluem nenhum software proprietário da Apple nem copiam código do `reims-vgpu` — os componentes de terceiros são obtidos diretamente de seus respectivos repositórios oficiais durante a instalação.
