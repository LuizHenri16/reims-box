# Contribuindo com o ReimsBox

Obrigado pelo interesse em contribuir com o **ReimsBox**! O objetivo do projeto é manter um appliance **ultraleve, auditável e sem dependências externas desnecessárias** sobre Debian 13 + KVM + Sway + `reims-vgpu`.

## Princípios do projeto

1. **Zero dependências Python externas:** todo código em `panel/`, `scripts/*.py` e `iso/live-installer/` utiliza **100% biblioteca padrão do Python 3.11+ (`stdlib`)**, rodando offline desde o primeiro boot.
2. **Apps macOS nativos sem Xcode pesado:** utilitários em `macos/*.swift` compilam apenas com `swiftc -O -framework Cocoa` (Command Line Tools).
3. **Privilégios centralizados:** scripts Bash em `scripts/` devem carregar `scripts/lib-sudo.sh` (`reims_require_non_root`, `reims_sudo`, `reims_sudo_write`) e `scripts/lib-paths.sh` (`reims_init_paths`), nunca travando sem TTY quando chamados pelo painel web.
4. **Segurança em disco:** qualquer alteração em `iso/live-installer/` deve manter guardas *fail-closed* para o modo `free_space` (nunca tocar em partições pré-existentes) e cobertura em `tests/test_live_installer.py`.

## Estrutura dos módulos do painel

- `panel/app.py` — Servidor HTTP/HTTPS (`PanelHandler`), cache estático gzip e fila de tarefas em background.
- `panel/paths.py` — Resolução de caminhos `~/.config/reims-box` e `~/.local/state/reims-box` (com migração automática do legado `reims-book`).
- `panel/vm.py` — Listagem/edição de `vm.toml`, snapshots, recomendação de hardware, onboarding Auto-macOS e alerta de segurança de RAM.
- `panel/display.py` — Brilho físico, parser EDID/DRM, multi-monitor Sway/`wlr-randr` e mapeamento de teclas no compositor.
- `panel/audio.py` — PipeWire/WirePlumber, latência (`quantum`), EQ 5 bandas em tempo real via `pw-cli` e filtro de microfone (WebRTC/RNNoise).
- `panel/network.py` — Wi-Fi (`nmcli`), Wireless/Bluetooth na VM e presets de Port-Forward (Deskflow, LocalSend, SMB).
- `panel/system.py` — Terminal web, saúde do host, bateria/térmico, motor `reims-ctl`, catálogo de Apps e atualização com rollback.
- `panel/backup.py` — Backup/Restore portátil `.reimsbackup.tar.zst` com verificação SHA-256.
- `panel/security.py` — TLS `:8443`, autenticação PBKDF2-SHA256 (PIN ou usuário/senha), proteção LAN e rate-limit.
- `panel/telemetry.py` — Telemetria dedicada de GPU (NVIDIA/AMD/Intel), ventoinhas, sensores e swap/zram.

## Validação local antes de abrir um PR

Execute todos os checks abaixo na raiz do repositório:

```bash
# 1. Sintaxe Bash e ShellCheck
find . -name "*.sh" -not -path "./.git/*" -type f -print0 | xargs -0 -n1 bash -n
find . -name "*.sh" -not -path "./.git/*" -type f -print0 | xargs -0 shellcheck -s bash -S error

# 2. Sintaxe Python
find . -name "*.py" -not -path "./.git/*" -type f -print0 | xargs -0 python3 -m py_compile

# 3. Suíte completa de testes unitários
python3 -m unittest discover -s tests -v
```

Em macOS, valide também os apps da barra de menus:

```bash
swiftc -O -framework Cocoa macos/ReimsBattery.swift -o /tmp/ReimsBoxBattery
swiftc -O -framework Cocoa macos/ReimsQuickControl.swift -o /tmp/ReimsBoxQuickControl
```

## Coletando diagnóstico para issues

Ao reportar problemas de hardware, anexe a saída de:

```bash
uname -a
reims-ctl --version
reims-ctl doctor
vulkaninfo --summary
tail -n 60 ~/.local/state/reims-box/last-session.log
```
