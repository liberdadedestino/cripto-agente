import os
import sys

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

if __name__ == "__main__" and (not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID):
    print("Defina TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID no ambiente (secrets do GitHub Actions). Nada foi enviado.", file=sys.stderr)
    sys.exit(1)

import asyncio
import time

import pandas as pd
import requests
import ta

def obter_fear_and_greed():
    try:
        res = requests.get("https://api.alternative.me/fng/", timeout=15).json()
        val = res['data'][0]['value']
        clas = res['data'][0]['value_classification']
        return f"{val} ({clas})"
    except:
        return "N/A"

# data-api.binance.vision é o mirror público oficial da Binance para dados de
# mercado, sem bloqueio geográfico (api.binance.com retorna 451 em runners
# dos EUA, ex.: GitHub Actions). api.binance.com fica como fallback.
FONTES_KLINES = ["https://data-api.binance.vision", "https://api.binance.com"]
MIN_CANDLES = 51  # EMA(50) + margem; RSI(14)/ATR(14) precisam de menos

def obter_dados_klines(symbol="BTCUSDT", interval="5m", limit=100):
    erros = []
    data = None
    for base in FONTES_KLINES:
        try:
            resp = requests.get(f"{base}/api/v3/klines",
                                params={"symbol": symbol, "interval": interval, "limit": limit},
                                timeout=15)
            if resp.status_code != 200:
                erros.append(f"{base}: HTTP {resp.status_code}")
                continue
            payload = resp.json()
            if not isinstance(payload, list) or len(payload) < MIN_CANDLES:
                erros.append(f"{base}: resposta inesperada ({type(payload).__name__}, "
                             f"{len(payload) if isinstance(payload, list) else 'sem candles'})")
                continue
            data = payload
            break
        except Exception as e:
            erros.append(f"{base}: {e}")
    if data is None:
        raise RuntimeError("Sem klines válidos de nenhuma fonte: " + "; ".join(erros))
    df = pd.DataFrame(data, columns=['time', 'open', 'high', 'low', 'close', 'volume', '_', '_', '_', '_', '_', '_'])
    df['close'] = df['close'].astype(float)
    df['high'] = df['high'].astype(float)
    df['low'] = df['low'].astype(float)
    df['volume'] = df['volume'].astype(float)
    return df

def analisar_mercado(symbol="BTCUSDT"):
    df = obter_dados_klines(symbol)
    
    # Indicadores Técnicos
    df['rsi'] = ta.momentum.rsi(df['close'], window=14)
    df['ema200'] = ta.trend.ema_indicator(df['close'], window=50)
    df['atr'] = ta.volatility.average_true_range(df['high'], df['low'], df['close'], window=14)
    
    if df[['rsi', 'ema200', 'atr']].iloc[-1].isna().any():
        raise RuntimeError(f"Indicadores não calcularam (candles insuficientes: {len(df)})")

    preco_atual = df['close'].iloc[-1]
    rsi_atual = df['rsi'].iloc[-1]
    atr_atual = df['atr'].iloc[-1]
    vol_atual = df['volume'].iloc[-1]
    vol_media = df['volume'].iloc[-21:-1].mean()
    
    # Detecção de Baleia (Volume 3x maior que a média)
    alerta_baleia = "⚠️ MOVIMENTO DE BALEIA DETECTADO!" if vol_atual > (vol_media * 3) else "Volume Normal"
    
    # Gestão de Risco
    sl = preco_atual - (atr_atual * 1.5)
    tp1 = preco_atual + (atr_atual * 1.5)
    tp2 = preco_atual + (atr_atual * 3.0)
    tp3 = preco_atual + (atr_atual * 4.5)
    
    # Viés da Tendência
    tendencia = "ALTA 🟢" if preco_atual > df['ema200'].iloc[-1] else "BAIXA 🔴"
    
    return {
        'preco': preco_atual,
        'rsi': round(rsi_atual, 2),
        'tendencia': tendencia,
        'baleia': alerta_baleia,
        'sl': round(sl, 2),
        'tp1': round(tp1, 2),
        'tp2': round(tp2, 2),
        'tp3': round(tp3, 2)
    }

async def disparar_telegram():
    # Sem try/except genérico: qualquer falha sobe e o processo sai != 0,
    # para o GitHub Actions ficar vermelho em vez de verde sem enviar.
    dados = analisar_mercado("BTCUSDT")
    sentimento = obter_fear_and_greed()

    mensagem = f"""
🚀 <b>AGENTE CRIPTO PRO - ANALISE DAY TRADE</b> 🚀

📌 <b>BTC/USDT:</b> ${dados['preco']:,.2f}
📈 <b>Tendencia:</b> {dados['tendencia']}
📊 <b>RSI (5m):</b> {dados['rsi']}
🧠 <b>Sentimento do Mercado:</b> {sentimento}
🐋 <b>Status Volume:</b> {dados['baleia']}

🎯 <b>GESTÃO DE RISCO SUGERIDA (ATR):</b>
🛑 <b>Stop Loss:</b> ${dados['sl']:,.2f}
✅ <b>Take Profit 1 (1:1.5):</b> ${dados['tp1']:,.2f}
🎯 <b>Take Profit 2 (1:2):</b> ${dados['tp2']:,.2f}
🚀 <b>Take Profit 3 (1:3):</b> ${dados['tp3']:,.2f}

🌐 <a href="https://liberdadedestino.github.io/cripto-agente/">Acessar Dashboard Pro</a>
"""
    url = f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage"
    payload = {
        "chat_id": TELEGRAM_CHAT_ID,
        "text": mensagem,
        "parse_mode": "HTML",
        "disable_web_page_preview": True
    }
    resp = requests.post(url, json=payload, timeout=15)
    try:
        resultado = resp.json()
    except ValueError:
        resultado = {}
    if resp.status_code != 200 or not resultado.get("ok"):
        # Só código/descrição do erro; nunca token nem chat id.
        raise RuntimeError(f"Telegram recusou o envio: HTTP {resp.status_code} "
                           f"{resultado.get('description', '')}".strip())
    print("Alerta enviado com sucesso!")

if __name__ == "__main__":
    if "--once" in sys.argv:
        # Modo agendado (GitHub Actions): roda uma vez e sai.
        # Falha (sem variáveis, sem dados, Telegram recusou) => exit 1,
        # para a execução ficar vermelha em vez de verde sem enviar.
        try:
            asyncio.run(disparar_telegram())
        except Exception as e:
            print(f"Erro ao disparar alerta: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        while True:
            try:
                asyncio.run(disparar_telegram())
            except Exception as e:
                print(f"Erro ao disparar alerta: {e}", file=sys.stderr)
            # Aguarda 3600 segundos (1 hora) antes do próximo disparo
            time.sleep(3600)
