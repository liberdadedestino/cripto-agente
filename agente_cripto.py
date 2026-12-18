import os
import sys

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

if __name__ == "__main__" and (not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID):
    print("Defina TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID no ambiente (Render > Environment). Nada foi enviado.")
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

def obter_dados_klines(symbol="BTCUSDT", interval="5m", limit=100):
    url = f"https://api.binance.com/api/v3/klines?symbol={symbol}&interval={interval}&limit={limit}"
    data = requests.get(url, timeout=15).json()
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
    try:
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
        requests.post(url, json=payload, timeout=15)
        print("Alerta enviado com sucesso!")
    except Exception as e:
        print(f"Erro ao disparar alerta: {e}")

if __name__ == "__main__":
    import sys
    if "--once" in sys.argv:
        # Modo agendado (GitHub Actions): roda uma vez e sai
        asyncio.run(disparar_telegram())
    else:
        while True:
            asyncio.run(disparar_telegram())
            # Aguarda 3600 segundos (1 hora) antes do próximo disparo
            time.sleep(3600)
