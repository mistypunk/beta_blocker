# Beta Blocker

Censura nudez em imagens e vídeos antes de você vê-los. Tudo roda localmente, na CPU, sem enviar nada para a internet.

O Beta Blocker tem dois modos, que podem ser usados juntos:

- **Proxy:** um proxy local (mitmproxy) intercepta as imagens e os vídeos que chegam por HTTP/HTTPS, cobre as áreas detectadas e entrega o arquivo já censurado ao navegador ou ao app.
- **Tela:** captura a tela, detecta nudez e cobre as regiões com uma janela transparente, sempre no topo, que deixa os cliques passarem. Funciona em qualquer programa.

A detecção usa o modelo [NudeNet](https://github.com/notAI-tech/NudeNet) por meio do pacote [`censor_core`](https://github.com/mistypunk/censorship_model).

## Download

Baixe o executável da sua plataforma na [página de releases](https://github.com/mistypunk/beta_blocker/releases/latest):

| Sistema | Arquivo |
|---|---|
| Windows | `BetaBlocker.exe` |
| Linux (X11) | `beta-blocker-linux-x86_64` |
| macOS (Apple Silicon) | `beta-blocker-macos-arm64` |

Requisitos:

- [`ffmpeg`](https://ffmpeg.org/download.html) no `PATH`, para censurar vídeos.
- Linux: `chmod +x beta-blocker-linux-x86_64` antes de executar.
- Binários sem assinatura podem disparar avisos (SmartScreen no Windows, Gatekeeper no macOS: clique com o botão direito > Abrir).
- O Windows e o macOS ainda não foram testados em máquina real.

## Uso

```bash
beta-blocker                 # bandeja + janela de configurações; proxy em 127.0.0.1:8899
beta-blocker --headless      # só o proxy, sem interface
beta-blocker --install-ca    # gera a CA local e tenta confiar nela
beta-blocker --system-proxy  # configura o proxy do sistema enquanto roda (Windows, GNOME)
beta-blocker --port 9000     # outra porta
beta-blocker-screen          # apenas o modo tela
```

Configuração do proxy:

1. **Confie na CA local** com `--install-ca` (ou importe `~/.config/beta-blocker/mitm/mitmproxy-ca-cert.pem`). Sem isso o HTTPS dá erro de certificado. A chave da CA fica só na sua máquina: não a compartilhe.
2. **Aponte o navegador/app para o proxy** (`127.0.0.1:8899`), ou use `--system-proxy`.

Todas as opções (classes a censurar, estilo, sensibilidade, monitores) ficam na janela de configurações e valem na hora. O arquivo fica em `~/.config/beta-blocker/config.json` (Linux), `%APPDATA%\beta-blocker\config.json` (Windows) ou `~/Library/Application Support/beta-blocker` (macOS).

Estilos de censura: *Redact bar*, *Pink mosaic*, *Scanline blur*, *Glitch*, *ASCII* e *β Stamp*.

### Linux: proxy transparente, sem configurar o navegador

```bash
sudo scripts/transparent.sh install   # configuração única: grupo, helper de firewall e sudoers restrito
beta-blocker --install-ca
```

Com isso, ao abrir o app todo o tráfego HTTP/HTTPS da máquina passa pelo proxy; ao sair, o redirecionamento é removido. Um watchdog desfaz as regras se o app for morto. Para remover tudo: `sudo scripts/transparent.sh uninstall`.

## Limitações

- Vídeos são baixados e reprocessados por inteiro antes de tocar (padrão: até 200 MB). Streaming adaptativo em fMP4 (DASH) não é suportado.
- Arquivos que não podem ser analisados são bloqueados (HTTP 451) por padrão; há uma opção para deixá-los passar.
- Apps com *certificate pinning* recusam a CA. Esses hosts passam a ser ignorados automaticamente e não são censurados.
- O proxy só vê tráfego HTTP(S): `data:`/`blob:`, chamadas de vídeo e conteúdo em cache não passam por ele.
- Modo tela: requer X11 no Linux (Wayland não é suportado).
- `--system-proxy` e o proxy transparente só existem no Windows/GNOME e no Linux, respectivamente. No macOS, configure o proxy à mão.

## Desenvolvimento

```bash
python -m venv .venv
.venv/bin/pip install -e ../censorship_model      # repositório censorship_model ao lado deste
.venv/bin/pip install -e '.[dev]'
.venv/bin/pytest -q
```

Para gerar o executável da sua plataforma:

```bash
.venv/bin/pip install pyinstaller
.venv/bin/python packaging/build.py               # saída em dist/
```

Os binários oficiais são gerados pelo GitHub Actions (`.github/workflows/build.yml`) a cada tag `v*` e anexados à release. Detalhes de arquitetura estão em [`CLAUDE.md`](CLAUDE.md).

## Licença

[AGPL-3.0](LICENSE), herdada do NudeNet.
