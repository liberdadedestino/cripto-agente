# RadarCripto — O mercado no seu radar

Bot + dashboard de leitura do mercado cripto (BTC em foco, alts em força relativa), rodando grátis no **GitHub Actions** de hora em hora e publicando o painel em GitHub Pages: https://liberdadedestino.github.io/cripto-agente/

> Leitura por indicadores — **não é recomendação de investimento** e nada aqui promete lucro. Os sinais são registrados para medir o desempenho real da estratégia, inclusive quando ela perde.

## O que o motor faz (`agente_cripto.py`, só `requests` + stdlib)

1. **Multi-timeframe 5m/15m/1h/4h/1d** — sinal só a favor da tendência maior (diário + 4h mandam, 1h confirma, 15m/5m dão o gatilho). Sem alinhamento, sem sinal.
2. **Regime tendência x lateral** (ADX + largura/percentil das Bandas de Bollinger) com lógica adaptativa: em tendência, continuação via pullback em EMA21/VWAP ou rompimento+reteste; em lateral, reversão à média nas bordas com RSI extremo.
3. **Suporte/resistência por pivôs** (com contagem de toques), **rompimento + reteste** e **VWAP do dia** (UTC).
4. **Derivativos públicos gratuitos**: funding rate, open interest e liquidações da última hora. Tenta a Binance Futures e cai para a **OKX pública** (a Binance bloqueia por geografia em runners dos EUA). Funding extremo bloqueia sinal a favor da multidão. Fonte sem resposta = campo "indisponível", nunca número inventado.
5. **Dominância do BTC** (CoinGecko) e **força relativa das alts vs BTC** (24h/7d, em pontos percentuais).
6. **Backtest em histórico** (1h, ~41 dias, tendência maior 4h, sem olhar o futuro, taxa 0,10% + slippage 0,05% por lado) e **registro de sinais** em `sinais.json` — entrada, stop, alvo, motivos, resultado em R, estatísticas e curva de capital. O workflow commita o arquivo de volta a cada hora.
7. **Gestão de risco**: posição dimensionada por **risco de 1% da banca**, stop sempre, sem alavancagem (nocional limitado à banca) e **limite de perda diária de 3%** pausando sinais novos.

## Dashboard (`index.html`, HTML/CSS/JS puro)

Marca RadarCripto (dourado/ciano sobre noturno), Medo & Ganância animado, preços ao vivo de 10 ativos, gráfico de candles interativo (5m–1d, crosshair com OHLC, zoom por rolagem/botões, EMAs, volume, suporte/resistência), matriz multi-timeframe com regime, painel de derivativos/dominância/força relativa, calculadora de risco, histórico/performance dos sinais com curva de capital e backtest. Dados reais sem chave (Binance `data-api.binance.vision`, OKX, CoinGecko, Alternative.me); falha de fonte aparece como "indisponível".

## Rodar localmente

```bash
pip install -r requirements.txt
python agente_cripto.py --dry-run    # analisa e imprime, sem Telegram
python agente_cripto.py --backtest   # só o backtest
TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... python agente_cripto.py --once
```

Variáveis opcionais: `RADAR_BANCA_USD` (1000), `RADAR_RISCO_PCT` (1), `RADAR_LIMITE_PERDA_DIA_PCT` (3).

## ⚠️ Segurança: token comprometido

Uma versão antiga deste repositório tinha o token do bot do Telegram escrito direto no código, em repositório público. **Apagar do código não resolve** — o valor continua no histórico do Git e deve ser tratado como comprometido.

### Passo a passo para o Luiz (fazer antes de publicar a correção)

1. No Telegram, abra o **@BotFather**.
2. Envie `/mybots`, escolha o bot do cripto-agente.
3. Toque em **API Token** → **Revoke current token** (ou envie `/revoke` e escolha o bot). Isso invalida o token exposto na hora.
4. Gere um token novo (`/token`, escolha o bot) e **não cole em chat, código ou commit**.
5. No GitHub, abra o repositório → **Settings → Secrets and variables → Actions** e cadastre:
   - `TELEGRAM_BOT_TOKEN` = token novo
   - `TELEGRAM_CHAT_ID` = id do chat que recebe os alertas
6. Só então publique esta versão corrigida (o código lê tudo do ambiente). O workflow roda de hora em hora e pode ser disparado manualmente em **Actions → RadarCripto → Run workflow**.

## Rodar localmente

```bash
pip install -r requirements.txt
TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... python agente_cripto.py
```

Sem as variáveis, o programa avisa e sai sem enviar nada. Veja `.env.example` (sem valores reais — nunca commite `.env`).
