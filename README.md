# Cripto Agente

Bot que analisa BTC/USDT (candles 5m da Binance: RSI, EMA, ATR, volume/"baleia" e índice Fear & Greed) e envia um alerta por hora no Telegram, com stop/take sugeridos pelo ATR. Dashboard premium em GitHub Pages (`index.html`, HTML/CSS/JS puro): preços ao vivo de 10 ativos (Binance `data-api.binance.vision`), gráfico de candles com EMAs/volume, RSI, suporte/resistência, leitura do momento em linguagem simples (viés comprador/vendedor/neutro com motivos e cenários — probabilidade, não recomendação), Fear & Greed (Alternative.me), rankings de sinais e seção de garimpo de airdrops com checklist anti-golpe. Atualiza sozinho a cada 45s. Roda grátis no **GitHub Actions** (`.github/workflows/radar-cripto.yml`, de hora em hora, modo `--once`); `render.yaml` ficou como alternativa paga.

> Fonte de klines: `data-api.binance.vision` (mirror público oficial, sem bloqueio geográfico), com fallback para `api.binance.com`. A API principal retorna HTTP 451 em runners dos EUA (GitHub Actions), o que já causou uma execução verde sem enviar alerta. Por isso o código valida as respostas e **qualquer falha sai com código 1** (execução vermelha), inclusive se o Telegram recusar o envio.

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
