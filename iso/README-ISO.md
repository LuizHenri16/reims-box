# Como gerar a ISO do ReimsBox (Debian 13)

## Opção 1 (Nova): ISO Live Visual (Tahoe Liquid Glass + Dual-Boot + Auto-macOS)

Gera uma ISO Live bootável em **Sway + WebKitGTK kiosk** com o mesmo tema visual do ReimsBox, acessibilidade (`A / A+ / A++`, Alto Contraste), barra visual de partições, 3 modos (**Espaço vazio / Dual-Boot seguro**, **Disco vazio / inteiro**, **Manual + GParted**), escolha prévia do macOS (**Sequoia 15 / Tahoe 26**) e pacote opcional **offline** do `reims-vgpu`:

```bash
sudo apt-get update && sudo apt-get install -y debootstrap squashfs-tools xorriso grub-pc-bin grub-efi-amd64-bin grub-common mtools
sudo ./iso/build-live-iso.sh --out iso/reimsbox-live-debian13-amd64.iso
# Opcional (offline):
sudo ./iso/build-live-iso.sh --reims-tarball ~/reims-ctl-linux-x86_64.tar.gz
```

## Opção 2 (Legado): Debian 13 netinst com preseed

Este diretorio tambem mantem o remaster da **ISO oficial do Debian 13 (netinst)** injetando:
- **`preseed.cfg`** — instalacao minima automatica (sem GNOME/KDE, com SSH e firmware `non-free-firmware`).
- **`reims-book/`** — todos os scripts e o painel web (`app.py`).
- **`reims-firstboot.service`** — roda o `install.sh` automaticamente no primeiro boot (assim que houver rede).

## Gerar a ISO (em Linux ou WSL2)

```bash
sudo apt-get update && sudo apt-get install -y xorriso curl
```

1. Baixe a ISO oficial **Debian 13 (trixie) amd64 netinst** em <https://www.debian.org/distrib/netinst> e salve como:
   `iso/debian-13-netinst-amd64.iso`
2. Rode o gerador:
   ```bash
   chmod +x iso/build-iso.sh iso/reims-firstboot.sh
   ./iso/build-iso.sh
   ```
3. A ISO final sai em:
   `iso/reimsbox-debian13-amd64.iso`

> Se estiver no Windows sem WSL2, basta abrir o PowerShell como administrador e rodar `wsl --install`, reiniciar e executar os passos acima dentro do Ubuntu do WSL2.

## Usar a ISO em desktop ou notebook

1. Grave `reimsbox-debian13-amd64.iso` no pendrive (via **Ventoy** ou **Rufus em modo DD**).
2. No menu de boot, escolha **`Instalar ReimsBox (Debian 13 - escolher particao)`**.
3. O instalador automatiza idioma, rede, usuario e pacotes, e **sempre abre o particionador manual** para voce escolher a particao desejada (sem apagar o disco inteiro).
   - Em dual-boot com Windows: escolha **Manual**, formate apenas a particao do Linux como **ext4** em **`/`**, e **reuse** a particao EFI existente em `/boot/efi` (**nao** formate a EFI!).
   - O `os-prober` ja vai incluido e habilitado no GRUB para manter o Windows no menu de boot.
4. Usuario padrao criado: **`reims`** / senha: **`reims`** (troque depois com `passwd`).
5. No primeiro boot com internet (cabo Ethernet recomendado), o servico `reims-firstboot` executa automaticamente o `install.sh`.
   - Para acompanhar o log: `tail -f /var/log/reims-book-firstboot.log`
   - Se o primeiro boot estiver sem internet, conecte via `./reims-book/scripts/connect-wifi.sh "REDE" "SENHA"` e rode `cd ~/reims-book && ./install.sh`.
