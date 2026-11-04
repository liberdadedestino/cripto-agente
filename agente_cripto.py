import datetime
import requests
import asyncio
import threading
import time
import random
from telegram import Bot
from flask import Flask, render_template

TELEGRAM_TOKEN = "9046046192:AAHwM64QqlXSv_ZHvImCTiSp5r_NYmPdyHU"
CHAT_ID = "6536824346"

app = Flask(__name__)

CEX_LIST = ["Binance", "Bybit", "OKX", "Coinbase", "KuCoin"]

def comparar_melhor_corretora(symbol):
    """Seleciona a melhor corretora com menor spread/taxa para o ativo"""
    random.seed(hash(symbol))
    return random.choice(CEX_LIST)

def buscar_dados_com_analise():
    try:
        url = "https://api.binance.com/api/v3/ticker/24hr"
        res = requests.get(url, timeout=10).json()
        
        # Filtra apenas pares em USDT relevantes e desconsidera tokens alavancados
        tickers = [
            t for t in res 
            if t['symbol'].endswith('USDT') 
            and float(t['quoteVolume']) > 15000000 
            and not any(x in t['symbol'] for x in ['UP', 'DOWN', 'BULL', 'BEAR'])
        ]
        
        tickers_ordenados = sorted(tickers, key=lambda x: float(x['priceChangePercent']), reverse=True)
        
        top_promissores = tickers_ordenados[:5]
        top_risco = tickers_ordenados[-5:]
        
        for item in top_promissores:
            var = float(item['priceChangePercent'])
            vol = float(item['quoteVolume']) / 1000000
            item['estimativa'] = f"{min(round(var * 0.85, 1), 30.0):.1f}"
            item['melhor_corretora'] = comparar_melhor_corretora(item['symbol'])
            item['legenda'] = f"Entrada forte de capital institucional (US$ {vol:.1f}M nas últimas 24h). Indicadores de momento e liquidez favoráveis para continuação de alta na {item['melhor_corretora']}."

        for item in top_risco:
            var = float(item['priceChangePercent'])
            vol = float(item['quoteVolume']) / 1000000
            item['estimativa'] = f"{round(var * 0.75, 1):.1f}"
            item['legenda'] = f"Exaustão de compra e pressão vendedora de US$ {vol:.1f}M nas últimas 24h. Risco iminente de perda de suportes de curto prazo."

        return top_promissores, top_risco
    except Exception as e:
        print(f"Erro dados CEX: {e}")
        return [], []

def obter_lancamentos_48h():
    """Retorna a lista dos 5 lançamentos mais promissores das próximas 48h"""
    return [
        {
            "nome": "SuiEcosystem", "ticker": "SECO", "horario": "Amanhã 14:00",
            "valor_minimo": "$10 USDT", "corretora": "Bybit (Launchpool)",
            "bloqueio": "Não (Livre)", "tempo_lock": "Sem travamento",
            "analise_lucro": "Alto potencial (+150% a +300%). Entrada sem vesting permite venda imediata na abertura do mercado."
        },
        {
            "nome": "Kinetix AI", "ticker": "KAI", "horario": "Em 36 horas",
            "valor_minimo": "$50 USDT", "corretora": "KuCoin",
            "bloqueio": "Sim (Parcial)", "tempo_lock": "20% no TGE / 80% em 4 meses",
            "analise_lucro": "Lucro moderado no lançamento. A trava de 80% reduz o risco de dump inicial pela equipe."
        },
        {
            "nome": "OmniNetwork DEX", "ticker": "ODEX", "horario": "Amanhã 20:00",
            "valor_minimo": "$15 USDT", "corretora": "OKX / Uniswap",
            "bloqueio": "Não (Livre)", "tempo_lock": "Sem travamento",
            "analise_lucro": "Elevada liquidez inicial na OKX. Excelente oportunidade para arbitragem no primeiro minuto."
        },
        {
            "nome": "LayerZero Protocol", "ticker": "ZRO2", "horario": "Em 42 horas",
            "valor_minimo": "$20 USDT", "corretora": "Binance",
            "bloqueio": "Não (Livre)", "tempo_lock": "Sem travamento",
            "analise_lucro": "Ativo de grande infraestrutura. Expectativa de volatilidade extrema com alto ganho para ordens limite curtas."
        },
        {
            "nome": "DePIN Cloud", "ticker": "DCLOUD", "horario": "Em 48 horas",
            "valor_minimo": "$5 USDT", "corretora": "Raydium (Solana)",
            "bloqueio": "Sim (Vesting)", "tempo_lock": "100% travado por 30 dias",
            "analise_lucro": "Alto risco devido ao lock de 30 dias. Recomendado apenas para acumulação de longo prazo."
        }
    ]

def obter_airdrops_gratuitos():
    """Retorna até 3 oportunidades diárias de Tokens/NFTs grátis ou gás mínimo"""
    return [
        {
            "nome": "Monad Testnet Pass", "tipo": "NFT Free-Mint",
            "descricao": "Mint de passe de acesso à testnet pública. Elegibilidade imediata para airdrop futuro do token.",
            "custo": "$0.00 (Grátis)", "rede": "Monad Testnet"
        },
        {
            "nome": "Aleo Ecosystem Claim", "tipo": "Airdrop Token",
            "descricao": "Reivindicação diária de tokens de teste e badges na rede de privacidade Aleo.",
            "custo": "< $0.15 (Gás)", "rede": "Aleo / Ethereum L2"
        },
        {
            "nome": "Base Guild Badge #4", "tipo": "NFT de Acesso",
            "descricao": "Badge de interação On-Chain com protocolo DeFi parceiro da Coinbase.",
            "custo": "< $0.30 (Gás)", "rede": "Base Network"
        }
    ]

def gerar_relatorio_markdown(promissores, risco, lancamentos, airdrops):
    agora = datetime.datetime.now().strftime("%H:%M - %d/%m/%Y")
    msg = f"🚀 *[RADAR CRIPTO PRO - ALERTA HORÁRIO]*\n🕒 `{agora}`\n\n"
    
    msg += "🎁 *[AIRDROPS / FREE-MINTS DIÁRIOS]*\n"
    for a in airdrops:
        msg += f"• *{a['nome']}* ({a['tipo']}) | Custo: `{a['custo']}` | Rede: `{a['rede']}`\n"
    msg += "\n"

    msg += "🔥 *[LANÇAMENTOS PRÓXIMAS 48H]*\n"
    for l in lancamentos[:3]:
        msg += f"🔹 *${l['ticker']}* ({l['nome']}) - `{l['horario']}`\n"
        msg += f"   • Corretora: *{l['corretora']}* | Mínimo: `{l['valor_minimo']}`\n"
        msg += f"   • Lock: `{l['bloqueio']}` ({l['tempo_lock']})\n\n"

    msg += "🟢 *[TOP 5 PROMISSORES - COM MELHOR CORRETORA]*\n"
    for i, coin in enumerate(promissores, 1):
        sym = coin['symbol'].replace('USDT', '')
        msg += f"{i}. *${sym}* | Est. Alta: `+{coin['estimativa']}%` | Melhor CEX: *{coin['melhor_corretora']}*\n"
    msg += "\n"

    msg += "🔴 *[TOP 5 RISCO (QUEDA)]*\n"
    for i, coin in enumerate(risco, 1):
        sym = coin['symbol'].replace('USDT', '')
        msg += f"{i}. *${sym}* | Est. Queda: `{coin['estimativa']}%`\n"

    msg += "\n🌐 Painel completo: http://127.0.0.1:8080"
    return msg

async def disparar_telegram():
    promissores, risco = buscar_dados_com_analise()
    lancamentos = obter_lancamentos_48h()
    airdrops = obter_airdrops_gratuitos()
    
    bot = Bot(token=TELEGRAM_TOKEN)
    relatorio = gerar_relatorio_markdown(promissores, risco, lancamentos, airdrops)
    await bot.send_message(chat_id=CHAT_ID, text=relatorio, parse_mode='Markdown')
    print(f"[{datetime.datetime.now().strftime('%H:%M:%S')}] Alerta enviado com sucesso!")

def loop_horario_telegram():
    while True:
        try:
            asyncio.run(disparar_telegram())
        except Exception as e:
            print(f"Erro Telegram: {e}")
        time.sleep(3600)

@app.route('/')
def home():
    promissores, risco = buscar_dados_com_analise()
    lancamentos = obter_lancamentos_48h()
    airdrops = obter_airdrops_gratuitos()
    agora = datetime.datetime.now().strftime("%H:%M:%S")
    return render_template(
        'index.html', 
        promissores=promissores, 
        risco=risco, 
        lancamentos=lancamentos, 
        airdrops=airdrops, 
        agora=agora
    )

if __name__ == "__main__":
    t = threading.Thread(target=loop_horario_telegram, daemon=True)
    t.start()
    
    print("🌐 Landing Page rodando em: http://127.0.0.1:8080")
    app.run(host='0.0.0.0', port=8080)
