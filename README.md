# Beta Blocker

> **Branch `feature/mitm-proxy`:** em vez de cobrir a tela, o app agora é um **proxy local** que intercepta imagens e vídeos no caminho (HTTP/HTTPS), censura o arquivo em si e entrega o resultado já censurado ao navegador/app. O modo antigo (captura de tela + overlay) continua no código e roda com `beta-blocker-screen`; as seções abaixo sobre captura/overlay valem só para ele.

## Modo proxy

```bash
beta-blocker                 # bandeja + janela de configurações; proxy em 127.0.0.1:8899
beta-blocker --headless      # só o proxy, sem interface
beta-blocker --port 9000     # outra porta (fica salva)
beta-blocker --install-ca    # gera a CA local e tenta confiar nela para o seu usuário
beta-blocker --system-proxy  # também configura o proxy do sistema enquanto roda (Windows, GNOME); restaura ao sair
```

1. **Aponte o app para o proxy** (`127.0.0.1:8899`, HTTP e HTTPS). `--system-proxy` faz isso no Windows e no GNOME; nos outros ambientes configure à mão ou lance o navegador com `--proxy-server=http://127.0.0.1:8899`.
2. **Confie na CA** (`--install-ca`, ou importe `~/.config/beta-blocker/mitm/mitmproxy-ca-cert.pem`). Sem isso o HTTPS dá erro de certificado. A chave dessa CA fica só na sua máquina: não a compartilhe.
3. Imagens (JPEG, PNG, WebP, BMP) e vídeos (MP4, WebM, MOV, MKV, segmentos HLS `.ts`, GIF) são analisados com o `censor_core`; as áreas detectadas são cobertas com o estilo escolhido e o arquivo é reenviado no lugar do original. Pedidos de `Range` são atendidos a partir da cópia censurada, então dá para dar seek.

### Em segundo plano, sem configurar o navegador (Linux)

Configuração única (pede sudo uma vez):

```bash
sudo scripts/transparent.sh install     # grupo "beta-blocker", helper de firewall e sudo sem senha só para ele
scripts/install-desktop.sh              # opcional: entrada "Beta Blocker" no menu de aplicativos
beta-blocker --install-ca               # confiar na CA (ou: sudo trust anchor --store <pem>)
```

Depois, rode `beta-blocker` quando quiser. Na janela (e no menu da bandeja) há dois interruptores independentes: **Proxy on** (censura de imagens/vídeos em trânsito; desligado, o redirecionamento é removido e nada é inspecionado) e **Screen** (censura direto na tela com o overlay, em qualquer programa; começa desligado). Ambos valem na hora e ficam salvos.

 Ele fica só como ícone na bandeja (clique esquerdo ou direito abre o menu: Settings, Pause, **Quit**). Enquanto está aberto, o HTTP/HTTPS da máquina inteira passa pelo proxy, então **qualquer navegador/app** é coberto sem opção de proxy. Ao dar Quit, o redirecionamento é desligado e a internet volta ao normal. Nada sobe no boot.

- Você só percebe o app quando ele censura algo: uma notificação de desktop (`notify-send`, no máximo uma a cada 10 s) diz de quais sites.
- O redirecionamento é feito por um helper de root (`/usr/local/lib/beta-blocker/fw-helper`) com um watchdog: se o app travar ou for morto, as regras são removidas em ~1 s. Não há como ficar sem internet por causa do proxy parado.
- O app se reinicia dentro do grupo `beta-blocker` (via `newgrp`, sem senha) porque esse grupo é isento do redirecionamento; é assim que as conexões do próprio proxy não voltam para ele. `--no-redirect` roda só como proxy comum; `--no-notify` desliga as notificações.
- Só imagens e vídeos são alterados; o resto é repassado em streaming. Mesmo assim o HTTPS de **todos** os programas é descriptografado enquanto o app está aberto; proteja a chave `~/.config/beta-blocker/mitm/mitmproxy-ca.pem`. QUIC (UDP 443) é bloqueado para os navegadores usarem TCP.
- Programas que recusam a CA (Node com CA embutida, apps com pinning) falham na primeira conexão; o proxy então passa a **não inspecionar aquele host** (guardado em `~/.config/beta-blocker/passthrough.txt`) e avisa por notificação. Esses hosts passam sem censura. `anthropic.com` e `claude.ai` já nascem isentos. O Firefox usa um repositório de certificados próprio: importe a CA nele, senão ele acaba em passthrough.
- A porta do redirecionamento é fixa (8898). Para remover tudo: `sudo scripts/transparent.sh uninstall`.
- Testado: redirecionamento + proxy transparente num namespace de rede isolado, o helper e o watchdog, a troca de grupo, o aprendizado de passthrough. Não testado: o fluxo completo com o sudoers e o grupo reais, e o ícone numa bandeja real.

Limites que importam:

- **Vídeo** precisa ser baixado e reprocessado inteiro antes de tocar (decodifica quadro a quadro com `ffmpeg`, que precisa estar no `PATH`, e recodifica em H.264). Funciona bem para clipes; vídeos longos demoram. Acima de `max_video_mb` (200 por padrão) o arquivo é tratado como "não analisável". Streaming adaptativo em fMP4 (DASH) não é suportado.
- **Falhou ao analisar** (arquivo corrompido, grande demais, formato não suportado): por padrão o arquivo é **bloqueado** (HTTP 451). Há uma opção para deixar passar.
- Apps com *certificate pinning* (vários apps móveis/desktop, às vezes o Discord) recusam a CA; use `ignore_hosts` no `config.json` (regexes) para não interceptar esses hosts, sabendo que eles passam sem censura.
- Só enxerga o que trafega por HTTP(S) via proxy: `data:`/`blob:` URIs, WebRTC/chamadas de vídeo e conteúdo já em cache do navegador não passam por ele (o proxy desativa o cache dos arquivos de mídia que reescreve).
- No selo (β Stamp), o texto embaixo do β aceita só caracteres ASCII nas imagens do proxy (o OpenCV não desenha emoji).
- Fora do Windows/GNOME, `--system-proxy` não faz nada; o suporte ao Windows ainda não foi testado numa máquina real.

---

App de desktop que captura a tela algumas vezes por segundo, detecta nudez localmente e cobre as regiões com uma tarja. A tarja é uma janela transparente, sempre no topo, que deixa os cliques passarem. Funciona em qualquer programa (navegador, Discord, visualizador de imagens...) porque trabalha em cima da tela, sem integração com nenhum app. Tudo roda offline, na CPU.

A detecção vem do [`censor_core`](../censorship_model), que usa o modelo NudeNet.

## Instalação (desenvolvimento)

```bash
python -m venv .venv
.venv/bin/pip install -e ../censorship_model      # o núcleo
.venv/bin/pip install -e '.[dev]'
```

## Uso

```bash
beta-blocker               # abre na bandeja; a janela de configurações abre na primeira execução
beta-blocker --settings    # abre direto nas configurações
beta-blocker --list-monitors
```

Clique no ícone da bandeja para abrir as configurações. O menu dele tem Pausar e Sair. Se não houver bandeja, a janela fica aberta, e fechá-la encerra o app.

### Configurações

Toda mudança vale na hora e é salva automaticamente em `~/.config/beta-blocker/config.json` (Linux) ou `%APPDATA%\beta-blocker\config.json` (Windows).

- **O que censurar:** as 18 partes do corpo que o modelo reconhece, em grupos (explícito, outras partes expostas, cobertas, rostos), com atalhos "Explicit only", "All exposed skin" e "None".
- **Estilo**, com a identidade visual preto e rosa:
  - *Redact bar:* bloco preto com borda rosa e β.
  - *Pink mosaic:* mosaico puxado para o rosa.
  - *Scanline blur:* blur forte com linhas de CRT por cima.
  - *Glitch:* faixas deslocadas, animado.
  - *ASCII:* blocos de sombra ░▒▓.
  - *β Stamp:* adesivo rosa com o β e um texto curto.

  O formato pode ser quadrado, arredondado ou oval, e cor base, cor de destaque e intensidade são ajustáveis, com preview ao vivo. Configurações com os estilos antigos são convertidas automaticamente.
- **Detecção:** sensibilidade, verificações por segundo, margem em volta da região e quais monitores proteger.

## Identidade visual

Preto e rosa, com cara de terminal. O β atravessado pela tarja rosa é o símbolo; o rosa só marca o que está ativo ou censurado. As fontes (Chakra Petch, JetBrains Mono e Silkscreen, licença OFL) ficam em `src/beta_blocker/assets/fonts` e vão dentro do executável. O tema do Qt está em `theme.py` e os estilos de censura em `brand_render.py`, que é usado pela tela e pelo proxy.

## Como funciona

```
captura (~30 fps) ─► rastreamento (move cada tarja junto com o conteúdo) ─► overlay
        └─► detector (NudeNet, só nos blocos da tela que mudaram) ─┘ acha conteúdo novo
```

- **Detecção e rastreamento separados:** o detector é pesado (~100 ms), então só procura coisas novas. Entre uma detecção e outra, cada tarja segue o próprio conteúdo a ~30 fps. Primeiro um casamento de padrões em baixa resolução acha o deslocamento sem se confundir com linhas de texto repetidas, depois o fluxo óptico (Lucas-Kanade) faz o ajuste fino. Assim a tarja acompanha rolagem, janelas arrastadas e vídeo.
- **Detecções atrasadas:** o detector analisa um quadro que já ficou para trás. Cada tarja guarda as posições recentes, então a detecção é comparada com onde a tarja estava naquele quadro e movida junto, sem criar tarja duplicada.
- **Conteúdo saindo da tela:** quando a imagem passa por baixo de algo fixo (barra do navegador, cabeçalho do chat), o app acha a borda da área fixa e corta a tarja ali. Ela some junto com a imagem.
- **Overlay:** a janela é pintada sólida e recortada com uma máscara (Shape) no formato das regiões. Funciona com ou sem compositor.
- **Windows 10 2004+:** a tarja fica oculta da captura (`SetWindowDisplayAffinity`), então o detector sempre vê o conteúdo real.
- **Linux X11:** a tarja aparece na própria captura, então o detector não vê o que está embaixo dela. A tarja vive enquanto consegue ser rastreada e é revista periodicamente.
- **Wayland:** não é suportado ainda.

### picom (Linux)

Com sombra e fade ligados, a tarja aparece aos poucos (fade-in). Para ela aparecer na hora, exclua a janela no `picom.conf`:

```
shadow-exclude = [ "name = 'Beta Blocker overlay'" ];
fade-exclude   = [ "name = 'Beta Blocker overlay'" ];
```

(Se essas listas já existirem no seu arquivo, acrescente o item nelas.)

## Desempenho (referência: CPU de 12 núcleos, monitor 1920×1080, X11)

- Detecção: cerca de 95 a 170 ms por passada. Só os blocos que mudaram são analisados.
- Rastreamento: cerca de 6 ms por tarja por quadro.
- CPU com o desktop em uso normal: cerca de 70% de um núcleo.
- Teste com rosto (tarja magenta), parte do tempo com o rosto em movimento e exposto (mais de 50% visível):

  | Cenário | Antes do rastreamento | Agora |
  |---|---|---|
  | Rolagem | 71% | 6 a 22% |
  | Vídeo | 52% | 6 a 11% |

  O que sobra é principalmente conteúdo novo entrando na tela, que espera uma passada do detector.

## Testes

```bash
.venv/bin/pytest -q
```

## Build (executável único)

```bash
.venv/bin/pip install pyinstaller
.venv/bin/python packaging/build.py      # gera dist/beta-blocker ou dist/BetaBlocker.exe
```

O PyInstaller só gera binário para o sistema em que está rodando. Os binários oficiais saem do GitHub Actions (`.github/workflows/build.yml`): cada tag `v*` gera `BetaBlocker.exe` e `beta-blocker` (Linux) e anexa os dois na release. O CI baixa o `censorship_model` do mesmo dono no GitHub.

- Linux: o binário é gerado no Ubuntu 22.04 e roda em distros com glibc igual ou mais nova. Precisa de X11.
- Windows: binários do PyInstaller sem assinatura podem receber aviso do SmartScreen ou do antivírus na primeira execução.
- Tamanho: cerca de 180 MB. A maior parte é Qt, OpenCV e ONNX Runtime. Na primeira abertura o executável se extrai, o que leva uns 2 s.

## Licença

AGPL-3.0 (herdada do NudeNet/`censor_core`).
