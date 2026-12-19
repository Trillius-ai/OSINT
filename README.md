# MIMIR // OSINT

Painel OSINT pessoal do estado do mundo inteiro. Nasceu num Raspberry Pi 4
em casa, mas corre em qualquer PC com Docker ou só com Python.
Fontes públicas e gratuitas, sem chaves de API. Recolha de 30 em 30 minutos.

## O que mostra

- Índice de tensão global (0 a 100), transparente e calculado só dos dados recolhidos:
  conflitos nas manchetes, desastres e alertas, mercados em queda e cibersegurança.
- Mapa mundial com sismos (USGS), alertas de desastre (GDACS) e eventos naturais (NASA EONET).
- Manchetes das últimas 24 horas (GDELT, com reserva Al Jazeera, ONU e BBC), com filtros por categoria.
- Mercados e energia: S&P 500, Dow Jones, Nasdaq, petróleo WTI, ouro, EUR/USD e Bitcoin.
- Vulnerabilidades exploradas mais recentes (CISA KEV).

## Instalar no teu PC

### 1. Obter o código

Com Git:

```bash
git clone https://github.com/Trillius-ai/Mimir-OSINT.git
cd Mimir-OSINT
```

Sem Git: na página do repositório no GitHub, botão verde **Code** →
**Download ZIP**, descompacta e entra na pasta.

### 2. Com Docker (recomendado)

Pré-requisito: Docker com o plugin Compose.

- Windows/Mac: [Docker Desktop](https://docs.docker.com/get-started/get-docker/)
  (já traz o Compose).
- Linux: [Docker Engine](https://docs.docker.com/engine/install/) +
  [plugin Compose](https://docs.docker.com/compose/install/linux/).

Confirma com `docker compose version` e depois, na pasta do projeto:

```bash
docker compose up -d --build
```

Abre <http://localhost:8090>. A primeira recolha demora alguns minutos
(dezenas de fontes públicas): no início o painel pode abrir vazio e
`http://localhost:8090/health` responder `503 degradado` — é normal,
passa a `ok` quando a primeira recolha termina. Depois recolhe de 30 em
30 minutos sozinho.

Os dados ficam em `./data/cache.json` na pasta do projeto (volume
`./data`), para o painel abrir logo com a última recolha.

Parar, atualizar e desinstalar:

```bash
docker compose down              # parar (os dados em ./data ficam)
git pull                         # atualizar o código
docker compose up -d --build     # reconstruir com a versão nova
docker compose down -v           # desinstalar contentor e volumes
docker rmi osint-mundo:local     # apagar também a imagem
```

Mudar porta ou timezone: edita o `compose.yaml` — em `ports`, o primeiro
número é a porta no teu PC (ex.: `"9000:8090"` abre em
`http://localhost:9000`). O timezone e as restantes opções vivem num
ficheiro `.env` opcional: copia `.env.example` para `.env` e ajusta
(ex.: `TZ=Europe/London`); sem `.env`, os valores por omissão funcionam.
Depois `docker compose up -d` outra vez.

### 3. Sem Docker (só Python)

Pré-requisito: [Python 3.11 ou superior](https://www.python.org/downloads/).
A app só usa a biblioteca padrão, não há nada para instalar com pip.
Na pasta do projeto:

```bash
# Linux/Mac
mkdir -p data
OSINT_CACHE=./data/cache.json OSINT_PORT=8090 python3 -m osint_mundo
```

```powershell
# Windows (PowerShell)
mkdir data -Force
$env:OSINT_CACHE = "./data/cache.json"; $env:OSINT_PORT = "8090"
python -m osint_mundo
```

Abre <http://localhost:8090>. Sem as variáveis, o cache vai para
`/data/cache.json` (caminho pensado para o contentor), por isso define
sempre `OSINT_CACHE` para um caminho local válido. `OSINT_PORT` muda a
porta. Para parar, `Ctrl+C`. Para atualizar, `git pull` e arranca outra vez.

### Notas para quem instala

- **Tradutor local opcional**: vem incluído em `tradutor/`, mas só
  arranca se pedires (`docker compose --profile tradutor up -d --build`).
  Sem ele, a tradução das manchetes usa um serviço público de reserva —
  funciona, mas pode ter limites de quota. Detalhes em
  [Tradutor local (opcional)](#tradutor-local-opcional).
- **Sem chaves de API**: tudo funciona sem chaves. As chaves documentadas
  mais abaixo são só para fontes planeadas e hoje **não têm efeito
  nenhum** — não estão no `.env.example` de propósito.
- **Licença**: este repositório ainda não tem ficheiro de licença, por
  isso não há permissão formal de reutilização/redistribuição além de
  veres e correres o código para uso pessoal. Fala com o autor se
  quiseres outro uso.
- Não exponhas a porta 8090 à internet: foi pensado para rede local.

## Tradutor local (opcional)

As manchetes podem ser mostradas traduzidas (língua definida nas opções
do separador Clima). Para traduzir, o painel — no browser — tenta
primeiro um **tradutor local** em `http://<hostname>:8091/translate`,
onde `<hostname>` é o mesmo endereço onde abriste o Mimir. Se esse
serviço não responder ou não souber traduzir, cai automaticamente para
o serviço público MyMemory, que tem limites de quota.

Se o tradutor viver noutro endereço — o caso típico é o Mimir atrás de
HTTPS (reverse proxy), onde o browser bloquearia o HTTP da porta 8091 —
define a URL completa na variável `OSINT_TRANSLATOR_URL` (no `.env`, ver
`.env.example`), por exemplo
`OSINT_TRANSLATOR_URL=https://tradutor.exemplo.com/translate`. O servidor
injeta essa URL na página; sem a variável, vale o comportamento por
omissão `http://<hostname>:8091/translate` descrito acima.

O tradutor vem incluído neste repositório, na pasta `tradutor/`, como
serviço **opcional** do compose. Para o instalares ao lado do Mimir:

```bash
docker compose --profile tradutor up -d --build
```

Isto constrói e arranca os dois serviços (Mimir na 8090, tradutor na
8091). Sem o `--profile tradutor`, o arranque normal não muda e as
manchetes traduzem pelo MyMemory. A imagem do tradutor tem cerca de
**540 MB** (modelos Argos EN↔PT dentro da imagem, sem PyTorch —
ver `tradutor/README.md`) e a primeira construção demora vários minutos a
descarregar dependências e modelos. Para parar só o tradutor:
`docker compose stop tradutor`. Configuração: a porta muda-se em
`ports` do serviço `tradutor` no `compose.yaml` (mantém a 8091 se
quiseres que o painel o encontre sem alterações); não precisa de
volume nem de chaves.

O contrato abaixo também serve para quem preferir construir o seu
próprio serviço compatível em vez de usar o incluído.

### Contrato do serviço

Corre na **porta 8091**, na mesma máquina ou rede onde o browser abre o
Mimir (o pedido parte do browser, não do contentor), e responde com
**CORS aberto** (`Access-Control-Allow-Origin: *` e tratamento do
`OPTIONS`), senão o browser bloqueia a chamada.

- `POST /translate` com JSON `{"q": "<texto>", "target": "pt"}` (alvo
  `pt` ou `en`) devolve JSON
  `{"translatedText": "<tradução>", "source": "<língua detetada>"}`.
- Se a língua detetada for igual ao alvo, devolve o **texto original
  intacto** com `source` igual ao alvo. Isto é importante: traduzir
  português para português com um modelo EN→PT inventa negações e
  estraga manchetes; o painel reconhece `source` igual à língua pedida
  e mostra o original.
- Língua não suportada ou falha: responde com erro (ex.: HTTP 422) e
  `{"translatedText": null, "source": "<língua detetada>"}`. O painel
  percebe e usa o MyMemory para essa manchete.
- `GET /health` devolve JSON com o estado, ex.:
  `{"status": "ok", "languages": ["en", "pt"]}` — serve para
  confirmares que o serviço está vivo sem abrir o painel.

### Notas de implementação (o incluído e alternativas)

O tradutor incluído usa
[Argos Translate](https://github.com/argosopentech/argos-translate)
(offline, gratuito) com os pacotes `translate-en_pt` e
`translate-pt_en`, num pequeno servidor HTTP em Python. Notas de quem
já passou por isto:

- **Tamanho**: conta com cerca de **540 MB** em disco/imagem. A
  tradução usa CTranslate2; o PyTorch/stanza foi removido substituindo
  a divisão de frases por MiniSBD (ONNX) — ver `tradutor/README.md`.
- **Deteção de língua**: manchetes curtas em português são fáceis de
  confundir com inglês. Vale a pena um teste simples de português
  (palavras frequentes e caracteres ã/õ/ç/ê) antes de qualquer
  detetor genérico, para o caso PT→PT devolver o original.
- **Modelos dentro do serviço**: instala os pacotes Argos na
  construção da imagem/instalação, não no arranque, para o serviço
  subir logo pronto e sem depender da rede.

### Confirmar que está a ser usado

1. `curl http://localhost:8091/health` responde `status: ok`.
2. Um `POST /translate` de teste com uma frase em inglês e
   `target: "pt"` devolve a tradução; com uma frase em português
   devolve o original com `source: "pt"`.
3. No painel, com a língua em Português, as manchetes aparecem
   traduzidas de forma consistente e sem erros de quota do MyMemory —
   sinal de que o tradutor local está a responder primeiro.

Não exponhas a porta 8091 à internet: é um serviço para a tua rede
local, sem autenticação.

## Como corre no Pi

Pacote Python só com biblioteca padrão, em imagem Docker própria
(`Dockerfile`, utilizador não-root, healthcheck em `/health`):

```bash
docker compose up -d --build
```

Painel em `http://<ip-do-pi>:8090`, só na rede local.
Acesso remoto privado por Tailscale Serve:

```bash
sudo tailscale serve --bg --https=8443 8090
```

Os dados recolhidos ficam em `data/cache.json`, para o painel abrir logo com a última recolha.

## Índice de tensão e histórico

O índice (0–100) soma dez componentes com tetos que totalizam 100:
conflitos ativos (War Map) 28, mercados 15, desastres 12, movimentos
militares 10, cibersegurança 10, bens essenciais 8, manchetes de
conflito (30 dias) 5, espaço 5, ar e mar 5 e sinais cruzados 2.

**Fórmula v4 (2026-12-17).** Cibersegurança sobe de 5 para 10 (desastres
15→12, bens essenciais 10→8), medindo pressão sem inventar impacto:
incidentes materiais declarados à SEC (8-K Item 1.05, confirmados,
até 3) + CISA KEV novos em 7 dias contra a mediana semanal de 90 dias
(até 2; semana normal ≈1) + alegações ransomware em setores críticos
contra baseline (até 2, rotuladas alegado/confiança baixa) + disrupção
IODA com outlier limitado por log (até 1,5) + fraude IA verificada em
90 dias (até 1,5). Dinheiro só quando divulgado e comparável. O painel
IA/quântico é mensal, de marcos verificáveis (PQC NIST, critérios de
qubits lógicos), e não entra no índice diário.

**Fórmula v3 (2026-12-17).** O componente militar já não usa o total
bruto de aeronaves (`mil_total / 60` seguia o ciclo diurno da aviação:
à noite na Europa o total é quase só EUA em horário diurno e inflacionava
o índice). Passou a ser, com saturação: aeronaves em zonas quentes
(Médio Oriente, Europa de Leste, Ásia-Pacífico; até 3,5) + regiões de
tensão Médio Oriente/Ásia-Pacífico (até 3) + escalada de aeronaves
quentes face à mesma hora em dias anteriores (z robusto, até 2,5; sem
linha de base suficiente é neutro) + navios militares (até 1). As
contagens militares (total, zonas quentes, regiões dos sinais físicos)
são calculadas sobre a lista completa da fonte adsb.lol, numa função
única (`military.py`) usada pela recolha de 30 em 30 min e pelo loop de
trajetos de 5 em 5 min; a lista de exibição do mapa continua truncada a
300 (quentes primeiro), mas já não contamina contagem nenhuma. Valores
de versões anteriores da fórmula não são comparáveis: o percentil e o
gráfico do histórico só usam a versão atual.

**Histórico instrumentado.** Cada recolha guarda em `history`
(`cache.json`, teto de 500 entradas ≈ 10 dias) o índice, a versão da
fórmula (`v`), os componentes (`parts`, chaves curtas), os inputs
principais (eventos de conflito, quota de manchetes, drawdown, VIX,
contagens militares por região, Kp, eletricidade, etc.) e a frescura
por componente (`fresh_s`: idade em segundos da fonte usada; `stale`:
componentes calculados com dados velhos ou em falta). Assim qualquer
subida do índice é auditável depois do facto. Na API (`/api`) o
histórico vai emagrecido — só `t`/`index`/`v`/`parts` — para a resposta
não inchar; inputs e frescura ficam na cache.

## Notas

- O índice de tensão é um resumo simples dos dados, não uma previsão.
- O GDELT limita pedidos com frequência; nesse caso as manchetes vêm dos feeds RSS de reserva.
- Nada é exposto à internet: rede local e tailnet apenas.

## Estrutura do projeto

```
osint_mundo/
  __main__.py    ponto de entrada (python -m osint_mundo)
  config.py      configuração por variáveis de ambiente
  state.py       estado partilhado
  fetch.py       acesso HTTP às fontes
  collect.py     recolha principal e índice de tensão
  cyber.py       pressão ciber (KEV/SEC/alegações/IODA/IA) e painel quântico
  extra.py       Polymarket, aeronaves militares, IPMA
  weather.py     clima de Portugal e radar RainViewer
  tracks.py      trajetos de aviões militares e navios AIS
  forecast.py    registo prospetivo de previsões e anomalias
  signals.py     sinais físicos e anomalia composta
  military.py    aeronaves militares: contagens completas e componente v3
  history.py     histórico instrumentado do índice (parts/inputs/frescura)
  backfill.py    preenchimento retroativo de 180 dias
  news.py        categorias de manchetes
  validate.py    validação de precisão/atualidade do estado
  server.py      servidor HTTP (página + /api + /health)
  templates/     index.html
tests/           testes das peças puras, sem rede
pyproject.toml   metadados do projeto (sem dependências)
Dockerfile       imagem própria (python:3.12-alpine, não-root, healthcheck)
compose.yaml     serviço Docker (build local, porta 8090, volume ./data)
.github/         CI: ruff + pytest + build Docker + smoke test
```

## Docker, CI e validação de dados

- **Docker**: `docker compose up -d --build` constrói `osint-mundo:local`
  (arm64 no Pi, amd64 no CI), corre como utilizador não-root e persiste
  os dados em `./data`. O entrypoint acerta as permissões do volume, por
  isso o `cache.json` antigo (de root) continua a funcionar.
- **Saúde e frescura**: `GET /health` devolve JSON com estado geral
  (`ok`/`degradado`, HTTP 200/503), idade da última recolha e de cada
  domínio lento (históricos, ofertas, manchetes 30 dias, satélites,
  trajetos), n.º de erros de fontes e o resultado da validação.
- **Validação**: no fim de cada recolha, `validate.py` verifica esquema,
  intervalos plausíveis (coordenadas, magnitudes, preços, probabilidades,
  componentes do índice dentro dos tetos e a somar o total), frescura
  (recolha > 75 min ou domínios de 6 h > 13 h geram aviso; timestamps no
  futuro são erro) e coerência cruzada (ex.: eventos de conflito 24 h).
  O resultado fica em `state["validation"]`; nunca derruba a recolha.
- **CI** (`.github/workflows/ci.yml`, em push/PR, sem segredos): ruff,
  pytest sem rede, `docker build` da imagem (sem push) e smoke test
  que sobe o contentor e exige resposta JSON de `/health`.
- **Scan de CVEs** (`.github/workflows/seguranca.yml`, em push/PR e
  semanalmente às segundas): Trivy sobre as dependências do
  repositório e sobre as imagens Docker construídas (Mimir e
  tradutor), com relatórios SARIF no separador Security do GitHub e
  como artefacto. O filesystem bloqueia em HIGH/CRITICAL com correção
  disponível; nas imagens só CRITICAL com correção bloqueia e HIGH é
  reportado, porque as imagens base trazem HIGHs corrigidos upstream
  mas ainda não incorporados. A action do Trivy vai fixada por SHA
  completo (as tags foram comprometidas em março de 2026).
- **Testes locais**: `pip install -r requirements-dev.txt && pytest -q -m "not ui"`
  (pytest/ruff são só de desenvolvimento; a app não tem dependências).
- **Testes de UI** (`tests/ui/`, Playwright + Chromium): mobile 390×844,
  desktop 1440×900, TV 1920×1080 e TV Samsung 1280×720; as 8 tabs com
  screenshot, sem overflow horizontal, sem erros de consola, mapa/globo/
  radar desenhados e TV sem scroll da página. Estado sintético e pedidos
  externos (Open-Meteo, RainViewer, tradutor) mockados — determinístico e
  sem rede. Correr: `playwright install chromium && pytest tests/ui -m ui`;
  screenshots em `tests/ui/screenshots/` (artifact no CI).

Sem dependências externas: só biblioteca padrão do Python 3.11+.

## Chaves de API (opcionais)

O Mimir funciona **sem nenhuma chave**: todas as fontes atuais são públicas.

> **Atenção: as chaves abaixo são para fontes extra ainda planeadas
> (incêndios por satélite em tempo quase real, conflitos curados) e hoje
> NÃO têm efeito nenhum.** O código não lê nenhuma destas variáveis e elas
> não estão no `.env.example` — preencher um `.env` com elas não muda
> nada no painel. Esta secção é só um registo de como as obter quando (e
> se) essas fontes forem integradas. As variáveis que o Mimir lê mesmo
> estão no `.env.example`.

Todas são gratuitas e pedidas em nome do utilizador; nenhuma deve ir para
o Git nem para a imagem Docker — quando forem integradas, guarda-as num
ficheiro `.env` local (ignorado pelo Git) ou em variáveis de ambiente do
serviço, e nunca as coles em chats ou issues.

### NASA FIRMS — MAP_KEY (pontos de calor de incêndios)

É uma chave **diferente** da chave geral da NASA (api.nasa.gov): a do
api.nasa.gov não serve para o FIRMS.

1. Abre <https://firms.modaps.eosdis.nasa.gov/api/map_key/> e escolhe
   **Get MAP_KEY**.
2. Introduz o teu email; a chave (32 caracteres) é emitida de imediato
   na página e/ou por email. Não precisa de conta Earthdata.
3. Limite: 5 000 transações por janela de 10 minutos — muito acima do
   que uma recolha de 30 em 30 minutos precisa.
4. Testar sem expor a chave em logs (vai no caminho do URL, por isso não
   registes URLs completos do FIRMS):
   `https://firms.modaps.eosdis.nasa.gov/api/area/csv/<MAP_KEY>/VIIRS_SNPP_NRT/-9.6,36.9,-6.2,42.2/1`
   Uma chave inválida devolve `Invalid MAP_KEY.` — verifica que copiaste
   só a chave, sem espaços antes/depois.
5. Variável prevista (sem efeito por agora): `FIRMS_MAP_KEY`.

### NASA (api.nasa.gov) — chave geral

Para APIs gerais da NASA (ex.: NeoWs/asteroides, APOD). Os asteroides do
Mimir vêm hoje do JPL sem chave, por isso esta é opcional.

1. Abre <https://api.nasa.gov/> e preenche o formulário de registo
   (nome, email e uso pretendido).
2. A chave chega por email, de imediato.
3. Limite típico: 1 000 pedidos por hora por chave.
4. Variável prevista (sem efeito por agora): `NASA_API_KEY`.

### UCDP — token de acesso (conflitos curados)

A API do Uppsala Conflict Data Program exige token desde 2025; os
downloads em massa continuam sem token.

1. Lê <https://ucdp.uu.se/apidocs/> — lá está o email atual do
   responsável pela API e um modelo de mensagem.
2. Envia um email curto a descrever o projeto/uso pretendido.
   Resposta indicada: 3 a 5 dias úteis. Gratuito.
3. O token vai no cabeçalho `x-ucdp-access-token` de cada pedido
   (não funciona colado na barra de endereços do browser).
4. Quota indicada: 5 000 pedidos por dia.
5. Variável prevista (sem efeito por agora): `UCDP_TOKEN`.

### ACLED — conta de acesso (conflitos curados)

1. Regista-te em <https://acleddata.com/> (Register / Access data) com
   o teu email e descreve o uso.
2. O nível de acesso e a atualidade dos dados dependem do tipo de conta
   aprovado; confirma as condições na conta antes de integrar.
3. Variáveis previstas (sem efeito por agora): `ACLED_EMAIL` e `ACLED_KEY` (conforme o método
   de autenticação indicado na conta).

### OpenSky Network — conta (aeronaves, opcional)

Os aviões militares vêm hoje do adsb.lol sem chave. Uma conta OpenSky
aumenta os créditos diários se um dia for preciso.

1. Regista-te em <https://opensky-network.org/>.
2. Usa as credenciais da conta na API; limites conforme o tipo de conta.
3. Variáveis previstas (sem efeito por agora): `OPENSKY_USERNAME` e `OPENSKY_PASSWORD`.

### Regras de segurança das chaves

- Uma chave por serviço, em nome do utilizador; nunca partilhar nem
  reutilizar chaves de terceiros.
- Guardar só em `.env` local ou variáveis de ambiente; `.env` está no
  `.gitignore` e nunca entra na imagem Docker.
- Se uma chave aparecer num log, commit ou chat, revoga-a e pede outra.
- Ao integrar uma fonte nova, documenta aqui a variável, o limite e o
  comportamento quando a chave falta (a app deve continuar a funcionar
  sem ela, apenas sem essa fonte).

## Deploy automático no Raspberry Pi (opcional)

No Pi do autor, o Mimir atualiza-se sozinho depois de o CI ficar verde.
O modelo é **pull**, sem self-hosted runner do GitHub — num repositório
público, um runner em casa executaria código vindo de forks, o que é um
risco desnecessário. Em vez disso, um timer systemd no Pi corre
`deploy/mimir-deploy.sh` de 10 em 10 minutos e o script:

1. Lê o último commit de `main` e o estado do CI desse commit na API
   pública do GitHub. Se o CI estiver a correr ou vermelho, não faz nada.
2. Se o commit for novo e o CI estiver verde em todos os workflows,
   faz clone/pull para `~/osint-mundo-deploy/repo` e constrói a imagem
   com tag por commit, sem parar o contentor atual.
3. Troca o contentor guardando o anterior parado como fallback, valida
   `/health` (estado `ok`) e `/api` (200) durante até ~4 minutos e só
   então apaga o antigo. Se a validação falhar, faz **rollback**
   automático para o contentor/imagem anterior.
4. Regista o commit deployado e o log em `~/osint-mundo-deploy/`
   (`deployed_commit`, `deploy.log`). Os dados em `~/osint-mundo/data`
   nunca são apagados e os outros contentores não são tocados. Com menos
   de 2 GB livres no cartão, o deploy é adiado.

Instalar no Pi:

```bash
mkdir -p ~/osint-mundo-deploy
cp deploy/mimir-deploy.sh ~/osint-mundo-deploy/
chmod +x ~/osint-mundo-deploy/mimir-deploy.sh
cp deploy/mimir-deploy.{service,timer} ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now mimir-deploy.timer
loginctl enable-linger "$USER"   # timer corre mesmo sem sessão aberta
# O utilizador tem de pertencer ao grupo docker (sudo usermod -aG docker "$USER")
# e, se o grupo foi adicionado depois de o gestor systemd do utilizador arrancar,
# é preciso reiniciar esse gestor ou a sessão para os grupos novos contarem.
```

Gerir:

- **Desligar**: `systemctl --user disable --now mimir-deploy.timer`
- **Forçar já**: `systemctl --user start mimir-deploy.service`
  (ou `MIMIR_DEPLOY_FORCE=1 ~/osint-mundo-deploy/mimir-deploy.sh` para
  redeployar o mesmo commit)
- **Rollback manual**: a imagem anterior fica em `osint-mundo:previous`;
  para voltar a ela, pára o contentor atual e arranca essa imagem com os
  mesmos parâmetros (porta 8090, volume `~/osint-mundo/data:/data`), ou
  apaga `~/osint-mundo-deploy/deployed_commit` depois de reverter o
  commit em `main`.
- **Ver estado**: `systemctl --user list-timers mimir-deploy.timer` e
  `tail ~/osint-mundo-deploy/deploy.log`.

## Upgrade: servidor doméstico (branch de evolução)

O Mimir continua a funcionar com Python puro; o serviço principal não exige GPU.
Num servidor com 32–64 GB RAM, o Ollama pode correr num serviço separado com
inferência em CPU e um modelo quantizado adequado à memória. A GT 1030 tem VRAM
limitada; não assumir aceleração CUDA ou compatibilidade sem validar o hardware.

- O índice passa a apresentar cobertura ponderada e estado provisório. Componentes
  sem observação conservam, quando disponível, o valor anterior da mesma versão;
  a cobertura mede disponibilidade, não probabilidade de verdade.
- Cache compatível com as versões anteriores, gravada atomicamente. SQLite WAL
  em `data/mimir.sqlite3` conserva os snapshots do índice; `/api/history` devolve
  até 500 entradas compactas. Não apagar o volume durante o upgrade.
- `/live` verifica o processo; `/health` mantém o contrato e expõe `data_quality`.
- Notícias relacionadas não são confirmação independente. A data de publicação
  desconhecida permanece desconhecida (GDELT seendate é observação, não publicação).
  URLs externos são filtrados. A lista mantém um título por cópias exatas, mas
  guarda até oito ligações alternativas; títulos semelhantes agrupam-se por
  intersecção lexical conservadora (sem encadear temas por uma única manchete).
  Os grupos são relativos à recolha, não IDs históricos de eventos. O domínio
  do URL é preferido ao rótulo fornecido pela fonte. Cópias e atribuições
  explícitas a agências são indícios, não demonstração de independência. O
  cálculo do índice mantém a fórmula e a contagem de linhas por título.
- A página inclui exportação JSON, contexto socioeconómico anual do Banco Mundial
  (Portugal, UE, mundo; stock migrante, PIB real e inflação) e análise local
  experimental opcional. O stock migrante não representa fluxos em tempo real.
- Configurar `MIMIR_OLLAMA_URL` e `MIMIR_OLLAMA_MODEL` no .env para ativar a
  análise. O endpoint deve ser local/privado e acessível pelo contentor; não
  encaminhar manchetes a serviços públicos. A síntese usa resposta JSON estruturada
  (Ollama /api/generate) e exige referências válidas às manchetes selecionadas
  (máximo 15). Alegações e incertezas são separadas e as fontes originais
  têm links. O modelo não verifica factos; referências válidas não garantem
  exactidão semântica. A síntese anterior é descartada quando muda a evidência;
  sem modelo, erro ou resposta inválida, há resumo determinístico sem IA.
  Não é necessária para a recolha funcionar.
- A cache offline no navegador requer HTTPS ou localhost e não guarda os
  detalhes de deslocações individuais. Os mapas externos continuam offline
  limitados. Não utilizar dados em cache para decisões urgentes.
- Compose conserva o binding anterior por omissão; para restringir o acesso,
  definir `MIMIR_BIND` para o IP privado apropriado ou `127.0.0.1` com reverse proxy local.
  O CD legado preserva o binding do contentor atual, salvo configuração explícita
  no ambiente do serviço ou no .env; novas instalações CD usam loopback.
  Não publicar na Internet; usar firewall e VPN ou reverse proxy autorizado.
- O CD legado exige os dois workflows e preserva o .env se existir em
  `~/osint-mundo/.env` ou no caminho indicado por `MIMIR_ENV_FILE`.

Fontes de referência:
- https://datahelpdesk.worldbank.org/knowledgebase/articles/1886674-new-features-and-enhancements-in-the-v2-api
- https://data.worldbank.org/indicator/SM.POP.TOTL
- https://docs.ollama.com/api/generate

Ainda pendentes de validação/implementação: migração completa dos eventos e
artigos para SQLite/FTS, calibração longitudinal, métricas fundiárias verificadas,
alertas configuráveis, expansão de fontes com licença validada, proteção de
branch, registry multi-arch e deployment Compose de ambos os serviços.
