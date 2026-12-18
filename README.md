# Cripto Agente

Bot que analisa BTC/USDT (candles 5m da Binance: RSI, EMA, ATR, volume/"baleia" e índice Fear & Greed) e envia um alerta por hora no Telegram, com stop/take sugeridos pelo ATR. Dashboard estático em GitHub Pages (`index.html`, widgets TradingView). Worker no Render (`render.yaml`).

## ⚠️ Segurança: token comprometido

Uma versão antiga deste repositório tinha o token do bot do Telegram escrito direto no código, em repositório público. **Apagar do código não resolve** — o valor continua no histórico do Git e deve ser tratado como comprometido.

### Passo a passo para o Luiz (fazer antes de publicar a correção)

1. No Telegram, abra o **@BotFather**.
2. Envie `/mybots`, escolha o bot do cripto-agente.
3. Toque em **API Token** → **Revoke current token** (ou envie `/revoke` e escolha o bot). Isso invalida o token exposto na hora.
4. Gere um token novo (`/token`, escolha o bot) e **não cole em chat, código ou commit**.
5. No Render, abra o serviço `cripto-bot-telegram` → **Environment** e cadastre:
   - `TELEGRAM_BOT_TOKEN` = token novo
   - `TELEGRAM_CHAT_ID` = id do chat que recebe os alertas
6. Só então publique esta versão corrigida (o código lê tudo do ambiente) e faça deploy no Render.

## Rodar localmente

```bash
pip install -r requirements.txt
TELEGRAM_BOT_TOKEN=... TELEGRAM_CHAT_ID=... python agente_cripto.py
```

Sem as variáveis, o programa avisa e sai sem enviar nada. Veja `.env.example` (sem valores reais — nunca commite `.env`).
