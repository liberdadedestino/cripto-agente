#!/usr/bin/env python3
"""
RadarCripto — "O mercado no seu radar".

Motor de leitura/sinais do BTC (e força relativa das alts) com:
  1. Multi-timeframe 5m/15m/1h/4h/1d — sinal só a favor da tendência maior
     (diário + 4h mandam; 1h confirma; 15m/5m dão o gatilho).
  2. Regime tendência x lateral (ADX + largura das Bandas de Bollinger) com
     lógica adaptativa: em tendência, continuação (pullback/rompimento+reteste);
     em lateral, reversão à média nas bordas (suporte/resistência).
  3. Suporte/resistência por pivôs, rompimento + reteste e VWAP do dia (UTC).
  4. Derivativos públicos gratuitos: funding rate, open interest e liquidações.
     Tenta a Binance Futures (fapi.binance.com) e cai para a OKX pública
     (a Binance bloqueia por geografia em runners dos EUA, ex. GitHub Actions).
     Se tudo falhar, o campo vem None e o relatório diz "indisponível".
  5. Dominância do BTC (CoinGecko, sem chave) e força relativa das alts vs BTC.
  6. Backtest em histórico (1h, sem olhar o futuro, com taxas/slippage) e
     registro de sinais com resultado/estatísticas em sinais.json, atualizado
     a cada execução (o workflow commita o arquivo de volta no repo).
  7. Gestão de risco: posição dimensionada por risco de 1% da banca, stop
     sempre presente e limite de perda diária (3% = 3R) pausando sinais novos.

Isto é leitura por indicadores — NÃO é recomendação de investimento e não
promete lucro. Sinais são registrados para medir o desempenho real da
estratégia ao longo do tempo, inclusive quando ela perde.

Segredos: TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID vêm só do ambiente
(secrets do GitHub Actions). Nunca escreva valores reais aqui.

Uso:
  python agente_cripto.py --once      # analisa, registra e envia no Telegram
  python agente_cripto.py --dry-run   # analisa e imprime (sem Telegram)
  python agente_cripto.py --backtest  # só o backtest em histórico
Variáveis opcionais: RADAR_BANCA_USD (padrão 1000), RADAR_RISCO_PCT (1),
RADAR_LIMITE_PERDA_DIA_PCT (3), RADAR_SINAIS_PATH (sinais.json).
"""

import json
import math
import os
import statistics
import sys
import time
from datetime import datetime, timezone

import requests

TELEGRAM_TOKEN = os.environ.get("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_CHAT_ID = os.environ.get("TELEGRAM_CHAT_ID", "")

BANCA_USD = float(os.environ.get("RADAR_BANCA_USD", "1000"))
RISCO_PCT = float(os.environ.get("RADAR_RISCO_PCT", "1"))          # % da banca por sinal
LIMITE_PERDA_DIA_PCT = float(os.environ.get("RADAR_LIMITE_PERDA_DIA_PCT", "3"))
SINAIS_PATH = os.environ.get(
    "RADAR_SINAIS_PATH",
    os.path.join(os.path.dirname(os.path.abspath(__file__)), "sinais.json"),
)

SYMBOL = "BTCUSDT"
TIMEFRAMES = ["5m", "15m", "1h", "4h", "1d"]
ALTS = ["ETH", "SOL", "BNB", "XRP", "ADA", "DOGE", "AVAX", "LINK", "POL"]

# data-api.binance.vision é o mirror público oficial da Binance para dados de
# mercado, sem bloqueio geográfico (api.binance.com retorna 451 em runners
# dos EUA, ex.: GitHub Actions). api.binance.com fica como fallback.
FONTES_KLINES = ["https://data-api.binance.vision", "https://api.binance.com"]
MIN_CANDLES = 60

TAXA_POR_LADO = 0.001      # 0,10% (spot típico)
SLIPPAGE_POR_LADO = 0.0005  # 0,05%


# ----------------------------------------------------------------------------
# Coleta de dados (APIs públicas, sem chave)
# ----------------------------------------------------------------------------

def _get_json(url, params=None, timeout=15):
    resp = requests.get(url, params=params, timeout=timeout,
                        headers={"User-Agent": "RadarCripto/2.0"})
    if resp.status_code != 200:
        raise RuntimeError(f"HTTP {resp.status_code} em {url.split('/')[2]}")
    return resp.json()


def obter_klines(symbol=SYMBOL, interval="1h", limit=300):
    """Candles [{t,open,high,low,close,volume}] da Binance pública."""
    erros = []
    for base in FONTES_KLINES:
        try:
            payload = _get_json(f"{base}/api/v3/klines",
                                {"symbol": symbol, "interval": interval, "limit": limit})
            if not isinstance(payload, list) or len(payload) < min(MIN_CANDLES, limit):
                erros.append(f"{base}: resposta inesperada")
                continue
            return [{"t": int(r[0]), "open": float(r[1]), "high": float(r[2]),
                     "low": float(r[3]), "close": float(r[4]), "volume": float(r[5])}
                    for r in payload]
        except Exception as e:  # tenta a próxima fonte
            erros.append(f"{base}: {e}")
    raise RuntimeError("Sem klines válidos de nenhuma fonte: " + "; ".join(erros))


def obter_fear_and_greed():
    try:
        data = _get_json("https://api.alternative.me/fng/?limit=1")["data"][0]
        return {"valor": int(data["value"]), "rotulo": data["value_classification"]}
    except Exception:
        return None


def obter_derivativos(symbol=SYMBOL):
    """
    Funding rate, open interest e liquidações recentes (BTC).
    Ordem: Binance Futures -> OKX pública. Degradação honesta: o que não
    vier fica None e a fonte usada é nomeada. Nunca inventa número.
    """
    base = symbol.replace("USDT", "")
    resultado = {"fonte": None, "funding_rate_pct": None, "open_interest_usd": None,
                 "liquidacoes_1h": None}

    # 1) Binance Futures (pode bloquear por geografia: HTTP 451/erro code 0)
    try:
        prem = _get_json("https://fapi.binance.com/fapi/v1/premiumIndex",
                         {"symbol": symbol}, timeout=10)
        oi = _get_json("https://fapi.binance.com/fapi/v1/openInterest",
                       {"symbol": symbol}, timeout=10)
        mark = float(prem["markPrice"])
        resultado.update(
            fonte="Binance Futures",
            funding_rate_pct=float(prem["lastFundingRate"]) * 100,
            open_interest_usd=float(oi["openInterest"]) * mark,
        )
        return resultado  # liquidações da Binance exigem websocket; sem REST público
    except Exception:
        pass

    # 2) OKX pública (sem chave, sem bloqueio geográfico conhecido)
    try:
        inst = f"{base}-USDT-SWAP"
        funding = _get_json("https://www.okx.com/api/v5/public/funding-rate",
                            {"instId": inst}, timeout=10)["data"][0]
        resultado["funding_rate_pct"] = float(funding["fundingRate"]) * 100
        resultado["fonte"] = "OKX"
    except Exception:
        pass
    try:
        inst = f"{base}-USDT-SWAP"
        oi = _get_json("https://www.okx.com/api/v5/public/open-interest",
                       {"instType": "SWAP", "instId": inst}, timeout=10)["data"][0]
        resultado["open_interest_usd"] = float(oi["oiUsd"])
        resultado["fonte"] = resultado["fonte"] or "OKX"
    except Exception:
        pass
    try:
        liq = _get_json("https://www.okx.com/api/v5/public/liquidation-orders",
                        {"instType": "SWAP", "uly": f"{base}-USDT",
                         "state": "filled", "limit": 100}, timeout=10)
        agora_ms = int(time.time() * 1000)
        longs = shorts = 0.0
        n = 0
        for grupo in liq.get("data") or []:
            for d in grupo.get("details") or []:
                ts = int(d.get("ts") or d.get("time") or 0)
                if agora_ms - ts > 3600_000:
                    continue
                # sz em contratos; ctVal do BTC-USDT-SWAP = 0,01 BTC
                valor_usd = float(d["sz"]) * 0.01 * float(d["bkPx"])
                if d.get("posSide") == "long":
                    longs += valor_usd
                elif d.get("posSide") == "short":
                    shorts += valor_usd
                n += 1
        resultado["liquidacoes_1h"] = {"longs_usd": round(longs, 2),
                                       "shorts_usd": round(shorts, 2), "eventos": n}
        resultado["fonte"] = resultado["fonte"] or "OKX"
    except Exception:
        pass
    return resultado


def obter_dominancia_btc():
    """Dominância do BTC (%) via CoinGecko público. None se falhar."""
    try:
        data = _get_json("https://api.coingecko.com/api/v3/global", timeout=10)["data"]
        return {"btc_pct": float(data["market_cap_percentage"]["btc"]),
                "eth_pct": float(data["market_cap_percentage"].get("eth", 0)) or None,
                "variacao_mercado_24h_pct": data.get("market_cap_change_percentage_24h_usd")}
    except Exception:
        return None


# ----------------------------------------------------------------------------
# Indicadores (puros, sem pandas/ta — fáceis de testar e de rodar no Actions)
# ----------------------------------------------------------------------------

def ema(valores, periodo):
    if len(valores) < periodo:
        return [None] * len(valores)
    k = 2 / (periodo + 1)
    saida = [None] * (periodo - 1)
    atual = sum(valores[:periodo]) / periodo
    saida.append(atual)
    for v in valores[periodo:]:
        atual = v * k + atual * (1 - k)
        saida.append(atual)
    return saida


def rsi(fechamentos, periodo=14):
    if len(fechamentos) <= periodo:
        return [None] * len(fechamentos)
    ganhos = perdas = 0.0
    for i in range(1, periodo + 1):
        delta = fechamentos[i] - fechamentos[i - 1]
        ganhos += max(delta, 0)
        perdas += max(-delta, 0)
    ganhos /= periodo
    perdas /= periodo
    saida = [None] * periodo
    saida.append(100.0 if perdas == 0 else 100 - 100 / (1 + ganhos / perdas))
    for i in range(periodo + 1, len(fechamentos)):
        delta = fechamentos[i] - fechamentos[i - 1]
        ganhos = (ganhos * (periodo - 1) + max(delta, 0)) / periodo
        perdas = (perdas * (periodo - 1) + max(-delta, 0)) / periodo
        saida.append(100.0 if perdas == 0 else 100 - 100 / (1 + ganhos / perdas))
    return saida


def atr(candles, periodo=14):
    trs = []
    for i, c in enumerate(candles):
        if i == 0:
            trs.append(c["high"] - c["low"])
        else:
            pc = candles[i - 1]["close"]
            trs.append(max(c["high"] - c["low"], abs(c["high"] - pc), abs(c["low"] - pc)))
    if len(trs) <= periodo:
        return [None] * len(candles)
    saida = [None] * periodo
    atual = sum(trs[1:periodo + 1]) / periodo
    saida.append(atual)
    for tr in trs[periodo + 1:]:
        atual = (atual * (periodo - 1) + tr) / periodo
        saida.append(atual)
    return saida


def adx(candles, periodo=14):
    """ADX de Wilder. Retorna lista alinhada aos candles (None no aquecimento)."""
    n = len(candles)
    if n < periodo * 2 + 1:
        return [None] * n
    trs, pdm, mdm = [], [], []
    for i in range(1, n):
        c, p = candles[i], candles[i - 1]
        trs.append(max(c["high"] - c["low"], abs(c["high"] - p["close"]),
                       abs(c["low"] - p["close"])))
        up = c["high"] - p["high"]
        down = p["low"] - c["low"]
        pdm.append(up if (up > down and up > 0) else 0.0)
        mdm.append(down if (down > up and down > 0) else 0.0)

    def suavizar(valores):
        atual = sum(valores[:periodo])
        out = [atual]
        for v in valores[periodo:]:
            atual = atual - atual / periodo + v
            out.append(atual)
        return out

    str_, spdm, smdm = suavizar(trs), suavizar(pdm), suavizar(mdm)
    dxs = []
    for tr, p, m in zip(str_, spdm, smdm):
        if tr == 0:
            dxs.append(0.0)
            continue
        pdi, mdi = 100 * p / tr, 100 * m / tr
        dxs.append(100 * abs(pdi - mdi) / (pdi + mdi) if (pdi + mdi) else 0.0)
    if len(dxs) < periodo:
        return [None] * n
    atual = sum(dxs[:periodo]) / periodo
    valores = [atual]
    for dx in dxs[periodo:]:
        atual = (atual * (periodo - 1) + dx) / periodo
        valores.append(atual)
    # dxs[0] corresponde ao candle `periodo`; ADX[0] ao candle 2*periodo-1
    saida = [None] * n
    inicio = 2 * periodo - 1
    for j, v in enumerate(valores):
        if inicio + j < n:
            saida[inicio + j] = v
    return saida


def bollinger(fechamentos, periodo=20, desvios=2.0):
    """(largura_% , %B) do último candle + percentil da largura no histórico."""
    if len(fechamentos) < periodo + 5:
        return None
    larguras = []
    for i in range(periodo - 1, len(fechamentos)):
        janela = fechamentos[i - periodo + 1:i + 1]
        media = sum(janela) / periodo
        dp = statistics.pstdev(janela)
        larguras.append((2 * desvios * dp) / media * 100 if media else 0.0)
    janela = fechamentos[-periodo:]
    media = sum(janela) / periodo
    dp = statistics.pstdev(janela)
    superior, inferior = media + desvios * dp, media - desvios * dp
    preco = fechamentos[-1]
    pct_b = (preco - inferior) / (superior - inferior) if superior > inferior else 0.5
    atual = larguras[-1]
    percentil = 100 * sum(1 for l in larguras if l <= atual) / len(larguras)
    return {"largura_pct": atual, "percentil": percentil, "pct_b": pct_b,
            "media": media, "superior": superior, "inferior": inferior}


def vwap_do_dia(candles_intraday):
    """VWAP ancorado no início do dia UTC (candles 15m/5m)."""
    if not candles_intraday:
        return None
    agora = datetime.now(timezone.utc)
    inicio_dia_ms = int(datetime(agora.year, agora.month, agora.day,
                                 tzinfo=timezone.utc).timestamp() * 1000)
    do_dia = [c for c in candles_intraday if c["t"] >= inicio_dia_ms]
    base = do_dia if len(do_dia) >= 4 else candles_intraday[-96:]
    num = den = 0.0
    for c in base:
        tp = (c["high"] + c["low"] + c["close"]) / 3
        num += tp * c["volume"]
        den += c["volume"]
    return num / den if den else None


def suporte_resistencia(candles, janela=5, olhar=120):
    """Pivôs (swing highs/lows) agrupados: suporte/resistência mais próximos."""
    recorte = candles[-olhar:]
    preco = candles[-1]["close"]
    topos, fundos = [], []
    for i in range(janela, len(recorte) - janela):
        trecho = recorte[i - janela:i + janela + 1]
        if recorte[i]["high"] == max(c["high"] for c in trecho):
            topos.append(recorte[i]["high"])
        if recorte[i]["low"] == min(c["low"] for c in trecho):
            fundos.append(recorte[i]["low"])
    # reforço: quantos pivôs perto do nível (tolerância 0,3%)
    def mais_proximo(niveis, acima):
        candidatos = [x for x in niveis if (x > preco * 1.0005 if acima else x < preco * 0.9995)]
        if not candidatos:
            return None
        nivel = min(candidatos) if acima else max(candidatos)
        toques = sum(1 for x in niveis if abs(x - nivel) / nivel <= 0.003)
        return {"preco": nivel, "toques": toques,
                "distancia_pct": (nivel / preco - 1) * 100}
    return {"resistencia": mais_proximo(topos, True),
            "suporte": mais_proximo(fundos, False)}


def rompimento_reteste(candles, sr):
    """
    Detecta rompimento recente de resistência/suporte com reteste:
    preço cruzou o nível, voltou a tocá-lo e reagiu na direção do rompimento.
    """
    if len(candles) < 30:
        return None
    preco = candles[-1]["close"]
    recentes = candles[-24:]
    for tipo, nivel_info in (("alta", sr.get("suporte")), ("baixa", sr.get("resistencia"))):
        # nível rompido vira suporte (alta) ou resistência (baixa) no reteste
        if not nivel_info:
            continue
        nivel = nivel_info["preco"]
        if tipo == "alta":
            rompeu = any(c["close"] > nivel * 1.002 for c in recentes[:-3])
            retestou = any(c["low"] <= nivel * 1.003 for c in recentes[-6:])
            reagiu = preco > nivel
        else:
            rompeu = any(c["close"] < nivel * 0.998 for c in recentes[:-3])
            retestou = any(c["high"] >= nivel * 0.997 for c in recentes[-6:])
            reagiu = preco < nivel
        if rompeu and retestou and reagiu:
            return {"direcao": tipo, "nivel": nivel}
    return None


# ----------------------------------------------------------------------------
# Leitura multi-timeframe + regime
# ----------------------------------------------------------------------------

def analisar_timeframe(candles):
    fechamentos = [c["close"] for c in candles]
    preco = fechamentos[-1]
    ema21 = ema(fechamentos, 21)[-1]
    ema50 = ema(fechamentos, 50)[-1]
    rsi_atual = rsi(fechamentos)[-1]
    atr_atual = atr(candles)[-1]
    adx_atual = adx(candles)[-1]
    bb = bollinger(fechamentos)

    if ema21 and ema50:
        if preco > ema21 > ema50:
            tendencia = "alta"
        elif preco < ema21 < ema50:
            tendencia = "baixa"
        else:
            tendencia = "neutra"
    else:
        tendencia = "neutra"

    # Regime: ADX manda; largura de Bollinger confirma (compressão = lateral)
    if adx_atual is None:
        regime = "indefinido"
    elif adx_atual >= 25:
        regime = "tendência"
    elif adx_atual <= 20:
        regime = "lateral"
    else:
        regime = "transição"
    if bb and bb["percentil"] <= 20 and regime == "transição":
        regime = "lateral (compressão)"

    return {
        "preco": preco, "tendencia": tendencia, "regime": regime,
        "ema21": ema21, "ema50": ema50, "rsi": rsi_atual,
        "atr": atr_atual, "adx": adx_atual,
        "bb_largura_pct": bb["largura_pct"] if bb else None,
        "bb_percentil": bb["percentil"] if bb else None,
        "bb_pct_b": bb["pct_b"] if bb else None,
        "volume_relativo": (candles[-1]["volume"] /
                            (sum(c["volume"] for c in candles[-21:-1]) / 20)
                            if len(candles) >= 21 else None),
    }


def forca_relativa_alts(btc_1d):
    """Retorno 24h e 7d de cada alt menos o do BTC (pontos percentuais)."""
    def retorno(candles, n):
        if len(candles) <= n:
            return None
        return (candles[-1]["close"] / candles[-1 - n]["close"] - 1) * 100
    btc_24h, btc_7d = retorno(btc_1d, 1), retorno(btc_1d, 7)
    saida = []
    for alt in ALTS:
        try:
            candles = obter_klines(f"{alt}USDT", "1d", 60)
            r24, r7 = retorno(candles, 1), retorno(candles, 7)
            saida.append({
                "ativo": alt,
                "retorno_24h_pct": round(r24, 2) if r24 is not None else None,
                "retorno_7d_pct": round(r7, 2) if r7 is not None else None,
                "vs_btc_24h_pp": round(r24 - btc_24h, 2) if None not in (r24, btc_24h) else None,
                "vs_btc_7d_pp": round(r7 - btc_7d, 2) if None not in (r7, btc_7d) else None,
            })
        except Exception:
            saida.append({"ativo": alt, "retorno_24h_pct": None, "retorno_7d_pct": None,
                          "vs_btc_24h_pp": None, "vs_btc_7d_pp": None})
    saida.sort(key=lambda x: (x["vs_btc_7d_pp"] is None, -(x["vs_btc_7d_pp"] or 0)))
    return saida


# ----------------------------------------------------------------------------
# Gestão de risco
# ----------------------------------------------------------------------------

def dimensionar_posicao(preco, stop, banca=BANCA_USD, risco_pct=RISCO_PCT):
    """Tamanho da posição para arriscar `risco_pct`% da banca até o stop."""
    distancia = abs(preco - stop)
    if distancia <= 0 or preco <= 0:
        return None
    risco_usd = banca * risco_pct / 100
    qtd = risco_usd / distancia
    nocional = qtd * preco
    # Spot sem alavancagem: nocional nunca passa da banca.
    if nocional > banca:
        qtd = banca / preco
        nocional = banca
        risco_usd = qtd * distancia
    return {"quantidade_btc": round(qtd, 6), "nocional_usd": round(nocional, 2),
            "risco_usd": round(risco_usd, 2), "risco_pct": round(risco_usd / banca * 100, 2),
            "distancia_stop_pct": round(distancia / preco * 100, 2)}


# ----------------------------------------------------------------------------
# Registro de sinais (sinais.json) + estatísticas + limite de perda diária
# ----------------------------------------------------------------------------

def carregar_registro():
    try:
        with open(SINAIS_PATH, encoding="utf-8") as f:
            reg = json.load(f)
        if isinstance(reg, dict) and isinstance(reg.get("sinais"), list):
            return reg
    except Exception:
        pass
    return {"versao": 2, "atualizado_em": None, "sinais": [], "backtest": None,
            "estatisticas": None, "estado": {}}


def salvar_registro(reg):
    reg["atualizado_em"] = datetime.now(timezone.utc).isoformat()
    tmp = SINAIS_PATH + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(reg, f, ensure_ascii=False, indent=1)
    os.replace(tmp, SINAIS_PATH)


def _resultado_r(sinal, preco_saida):
    entrada, stop = sinal["entrada"], sinal["stop"]
    risco = abs(entrada - stop)
    if risco == 0:
        return 0.0
    bruto = (preco_saida - entrada) if sinal["direcao"] == "long" else (entrada - preco_saida)
    # custos de ida e volta sobre o nocional, convertidos para R
    custos = entrada * 2 * (TAXA_POR_LADO + SLIPPAGE_POR_LADO)
    return round((bruto - custos) / risco, 3)


def avaliar_sinais_abertos(reg, candles_5m):
    """Fecha sinais que bateram stop/alvo (conservador: stop primeiro no candle)."""
    agora = datetime.now(timezone.utc)
    for sinal in reg["sinais"]:
        if sinal["status"] != "aberto":
            continue
        entrada_em = datetime.fromisoformat(sinal["aberto_em"])
        desde = int(entrada_em.timestamp() * 1000)
        relevantes = [c for c in candles_5m if c["t"] >= desde]
        long = sinal["direcao"] == "long"
        fechou = None
        for c in relevantes:
            if long:
                if c["low"] <= sinal["stop"]:
                    fechou = (sinal["stop"], "stop")
                    break
                if c["high"] >= sinal["alvo"]:
                    fechou = (sinal["alvo"], "alvo")
                    break
            else:
                if c["high"] >= sinal["stop"]:
                    fechou = (sinal["stop"], "stop")
                    break
                if c["low"] <= sinal["alvo"]:
                    fechou = (sinal["alvo"], "alvo")
                    break
        if fechou is None and (agora - entrada_em).total_seconds() > 72 * 3600:
            fechou = (candles_5m[-1]["close"], "tempo (72h)")
        if fechou:
            preco_saida, motivo = fechou
            sinal.update(status="encerrado", saida=preco_saida, motivo_saida=motivo,
                         encerrado_em=agora.isoformat(),
                         resultado_r=_resultado_r(sinal, preco_saida))


def estatisticas(reg):
    encerrados = [s for s in reg["sinais"] if s["status"] == "encerrado"]
    abertos = [s for s in reg["sinais"] if s["status"] == "aberto"]
    rs = [s["resultado_r"] for s in encerrados]
    vitorias = [r for r in rs if r > 0]
    derrotas = [r for r in rs if r <= 0]
    # curva de capital em R e drawdown máximo
    capital = pico = dd_max = 0.0
    curva = []
    for s in sorted(encerrados, key=lambda x: x["encerrado_em"] or ""):
        capital += s["resultado_r"]
        pico = max(pico, capital)
        dd_max = max(dd_max, pico - capital)
        curva.append({"em": s["encerrado_em"], "capital_r": round(capital, 3)})
    hoje = datetime.now(timezone.utc).date().isoformat()
    r_hoje = sum(s["resultado_r"] for s in encerrados
                 if (s["encerrado_em"] or "")[:10] == hoje)
    return {
        "sinais_total": len(reg["sinais"]),
        "abertos": len(abertos),
        "encerrados": len(encerrados),
        "taxa_acerto_pct": round(100 * len(vitorias) / len(rs), 1) if rs else None,
        "resultado_total_r": round(sum(rs), 3) if rs else 0.0,
        "expectativa_r": round(sum(rs) / len(rs), 3) if rs else None,
        "profit_factor": (round(sum(vitorias) / abs(sum(derrotas)), 2)
                          if derrotas and sum(derrotas) != 0 else None),
        "drawdown_max_r": round(dd_max, 3),
        "resultado_hoje_r": round(r_hoje, 3),
        "curva_capital_r": curva[-200:],
    }


def limite_diario_atingido(reg):
    """Perda do dia (em R) já bateu o limite? 1R = RISCO_PCT% da banca."""
    stats = estatisticas(reg)
    perda_hoje_pct = -stats["resultado_hoje_r"] * RISCO_PCT
    return perda_hoje_pct >= LIMITE_PERDA_DIA_PCT, stats


# ----------------------------------------------------------------------------
# Estratégia: gera (ou não) um sinal, só a favor da tendência maior
# ----------------------------------------------------------------------------


def momentum_intradiario(candles_1h, candles_15m, sentimento=None):
    """
    Leitura do MOMENTO (o que faltou em 22/12: BTC +5,5% no dia com o Radar
    preso num short de tendência maior). Combina variação 1h/4h/24h, volume
    relativo, rompimento da máxima/mínima de 24h, posição vs VWAP e
    Fear & Greed num score de -100 (pressão vendedora) a +100 (compradora).
    Não gera sinal sozinho: serve para (a) bloquear/invalidar sinal contra o
    movimento e (b) alertar virada de sentimento mesmo contra a tendência maior.
    """
    def variacao(candles, n):
        if len(candles) <= n or not candles[-1 - n]["close"]:
            return None
        return (candles[-1]["close"] / candles[-1 - n]["close"] - 1) * 100

    preco = candles_1h[-1]["close"]
    v1h, v4h, v24h = variacao(candles_1h, 1), variacao(candles_1h, 4), variacao(candles_1h, 24)
    ultimas24 = candles_1h[-25:-1] or candles_1h[:-1]
    max24 = max(c["high"] for c in ultimas24) if ultimas24 else None
    min24 = min(c["low"] for c in ultimas24) if ultimas24 else None
    rompeu_alta = bool(max24 and preco >= max24)
    rompeu_baixa = bool(min24 and preco <= min24)
    vols = [c["volume"] for c in candles_1h[-21:-1]]
    volume_rel = (candles_1h[-1]["volume"] / (sum(vols) / len(vols))) if vols and sum(vols) else None
    vwap = vwap_do_dia(candles_15m)
    acima_vwap = bool(vwap and preco > vwap)
    fg = sentimento.get("valor") if sentimento else None

    score = 0.0
    if v1h is not None:
        score += max(-25, min(25, v1h * 12))
    if v4h is not None:
        score += max(-30, min(30, v4h * 8))
    if v24h is not None:
        score += max(-20, min(20, v24h * 4))
    if rompeu_alta:
        score += 15
    if rompeu_baixa:
        score -= 15
    if volume_rel and volume_rel >= 1.5 and v1h:
        score += 10 if v1h > 0 else -10
    if vwap:
        score += 5 if acima_vwap else -5
    if fg is not None:
        # sentimento extremo contra o movimento = alerta de exaustão, peso leve
        score += max(-5, min(5, (fg - 50) / 10))
    score = round(max(-100, min(100, score)), 1)

    if score >= 45:
        rotulo = "pressão compradora forte"
    elif score >= 20:
        rotulo = "pressão compradora"
    elif score <= -45:
        rotulo = "pressão vendedora forte"
    elif score <= -20:
        rotulo = "pressão vendedora"
    else:
        rotulo = "momento neutro"
    return {
        "score": score, "rotulo": rotulo,
        "variacao_1h_pct": round(v1h, 2) if v1h is not None else None,
        "variacao_4h_pct": round(v4h, 2) if v4h is not None else None,
        "variacao_24h_pct": round(v24h, 2) if v24h is not None else None,
        "volume_relativo_1h": round(volume_rel, 2) if volume_rel else None,
        "rompeu_maxima_24h": rompeu_alta, "rompeu_minima_24h": rompeu_baixa,
        "acima_vwap": acima_vwap, "fear_and_greed": fg,
    }


def invalidar_sinais_contra_momentum(reg, preco, momentum):
    """Fecha sinal aberto quando o momento vira forte contra ele (ex.: short
    aberto e score >= +45). Não espera o stop: a tese morreu antes."""
    fechados = []
    for s in reg["sinais"]:
        if s["status"] != "aberto":
            continue
        contra = (s["direcao"] == "short" and momentum["score"] >= 45) or \
                 (s["direcao"] == "long" and momentum["score"] <= -45)
        if contra:
            s["status"] = "encerrado"
            s["encerrado_em"] = datetime.now(timezone.utc).isoformat()
            s["saida"] = round(preco, 2)
            s["motivo_saida"] = "invalidacao_momentum"
            s["resultado_r"] = _resultado_r(s, preco)
            fechados.append(s["id"])
    return fechados


def gerar_sinal(leitura, candles_por_tf, derivativos, reg, momentum=None):
    """
    Retorna (sinal|None, motivos_sem_sinal).
    Regras duras: tendência maior (1d+4h) define a direção permitida;
    regime define a lógica; stop sempre; sem duplicar sinal aberto.
    """
    preco = leitura["1h"]["preco"]
    maior_alta = leitura["1d"]["tendencia"] == "alta" and leitura["4h"]["tendencia"] == "alta"
    maior_baixa = leitura["1d"]["tendencia"] == "baixa" and leitura["4h"]["tendencia"] == "baixa"
    if not (maior_alta or maior_baixa):
        return None, ["tendência maior (diário+4h) sem alinhamento — sem sinal contra/neutro"]
    direcao = "long" if maior_alta else "short"
    sinal_dir = 1 if direcao == "long" else -1

    # --- momento manda: nunca abrir contra pressão forte contrária ---
    if momentum:
        if direcao == "short" and momentum["score"] >= 35:
            return None, [f"momento comprador forte (score {momentum['score']:+.0f}, "
                          f"24h {momentum['variacao_24h_pct']:+.1f}%) contra a tendência maior "
                          f"— short bloqueado, aguardando o movimento esfriar"]
        if direcao == "long" and momentum["score"] <= -35:
            return None, [f"momento vendedor forte (score {momentum['score']:+.0f}, "
                          f"24h {momentum['variacao_24h_pct']:+.1f}%) contra a tendência maior "
                          f"— long bloqueado, aguardando o movimento esfriar"]

    pausado, _ = limite_diario_atingido(reg)
    if pausado:
        return None, [f"limite de perda diária ({LIMITE_PERDA_DIA_PCT}%) atingido — sinais pausados hoje"]
    if any(s["status"] == "aberto" and s["direcao"] == direcao for s in reg["sinais"]):
        return None, [f"já existe sinal {direcao} aberto — aguardando desfecho"]

    regime_1h = leitura["1h"]["regime"]
    atr_1h = leitura["1h"]["atr"] or preco * 0.005
    rsi_15m = leitura["15m"]["rsi"]
    sr = suporte_resistencia(candles_por_tf["1h"])
    rr = rompimento_reteste(candles_por_tf["1h"], sr)
    vwap = vwap_do_dia(candles_por_tf["15m"])
    motivos, score = [], 0

    # --- lógica adaptativa por regime ---
    if regime_1h.startswith("lateral"):
        # Reversão à média só na borda a favor da tendência maior:
        # long perto do suporte com RSI sobrevendido; short perto da resistência.
        borda = sr["suporte"] if direcao == "long" else sr["resistencia"]
        if not borda or abs(borda["distancia_pct"]) > 0.8:
            return None, ["regime lateral e preço longe da borda — sem reversão à média"]
        if direcao == "long" and not (rsi_15m and rsi_15m <= 38):
            return None, ["lateral: aguardando RSI 15m sobrevendido no suporte"]
        if direcao == "short" and not (rsi_15m and rsi_15m >= 62):
            return None, ["lateral: aguardando RSI 15m sobrecomprado na resistência"]
        motivos.append(f"lateral: reversão à média na borda ({borda['preco']:,.0f}, "
                       f"{borda['toques']} toques) a favor da tendência maior")
        score += 2
        stop = preco - sinal_dir * max(1.2 * atr_1h, abs(preco - borda["preco"]) + 0.5 * atr_1h)
        alvo = leitura["1h"]["ema21"] or preco + sinal_dir * 1.5 * atr_1h  # média
        if sinal_dir * (alvo - preco) < 0.8 * abs(preco - stop):
            return None, ["lateral: alvo (média) perto demais para o risco — R:R ruim"]
    else:
        # Tendência/transição: continuação — pullback em EMA21/VWAP ou
        # rompimento+reteste, com gatilho de momentum no 15m/5m.
        ema21_1h = leitura["1h"]["ema21"]
        perto_ema = ema21_1h and abs(preco / ema21_1h - 1) * 100 <= 0.6
        perto_vwap = vwap and abs(preco / vwap - 1) * 100 <= 0.6
        if rr and rr["direcao"] == ("alta" if direcao == "long" else "baixa"):
            motivos.append(f"rompimento + reteste do nível {rr['nivel']:,.0f} confirmado")
            score += 3
        elif perto_ema or perto_vwap:
            onde = "EMA21 (1h)" if perto_ema else "VWAP do dia"
            motivos.append(f"pullback até {onde} dentro da tendência maior")
            score += 2
        else:
            return None, ["tendência sem pullback em EMA21/VWAP nem rompimento+reteste — aguardando ponto de entrada"]
        # gatilho: RSI 15m a favor, sem extremo contrário
        if rsi_15m is not None:
            if direcao == "long" and rsi_15m > 72:
                return None, ["RSI 15m sobrecomprado — não perseguir o preço"]
            if direcao == "short" and rsi_15m < 28:
                return None, ["RSI 15m sobrevendido — não perseguir o preço"]
            if (direcao == "long" and rsi_15m >= 50) or (direcao == "short" and rsi_15m <= 50):
                motivos.append(f"momentum 15m a favor (RSI {rsi_15m:.0f})")
                score += 1
        stop = preco - sinal_dir * 1.5 * atr_1h
        # stop atrás do suporte/resistência se estiver perto (estrutura)
        nivel = (sr["suporte"] if direcao == "long" else sr["resistencia"])
        if nivel and 0 < sinal_dir * (preco - nivel["preco"]) < 2.2 * atr_1h:
            stop = nivel["preco"] - sinal_dir * 0.4 * atr_1h
            motivos.append(f"stop atrás do {'suporte' if direcao == 'long' else 'resistência'} "
                           f"{nivel['preco']:,.0f} ({nivel['toques']} toques)")
        alvo = preco + sinal_dir * 1.5 * abs(preco - stop)   # 1,5R
        alvo2 = preco + sinal_dir * 2.5 * abs(preco - stop)  # 2,5R

    if regime_1h.startswith("lateral"):
        alvo2 = alvo  # na reversão à média o alvo é a média, sem extensão

    # --- filtro de derivativos: funding extremo contra a posição = multidão ---
    funding = derivativos.get("funding_rate_pct") if derivativos else None
    if funding is not None:
        if direcao == "long" and funding >= 0.05:
            return None, [f"funding muito positivo ({funding:.3f}%) — longs lotados, risco de liquidação em cascata"]
        if direcao == "short" and funding <= -0.05:
            return None, [f"funding muito negativo ({funding:.3f}%) — shorts lotados, risco de short squeeze"]
        motivos.append(f"funding saudável ({funding:.3f}%)")
        score += 1

    posicao = dimensionar_posicao(preco, stop)
    agora = datetime.now(timezone.utc)
    sinal = {
        "id": f"{agora.strftime('%Y%m%d%H%M')}-BTC-{direcao}",
        "ativo": "BTC/USDT", "direcao": direcao, "status": "aberto",
        "aberto_em": agora.isoformat(), "encerrado_em": None,
        "entrada": round(preco, 2), "stop": round(stop, 2),
        "alvo": round(alvo, 2), "alvo2": round(alvo2, 2),
        "rr_alvo": round(abs(alvo - preco) / abs(preco - stop), 2),
        "regime_1h": regime_1h, "score": score, "motivos": motivos,
        "posicao": posicao, "saida": None, "motivo_saida": None, "resultado_r": None,
        "contexto": {
            "tendencia_maior": "alta" if maior_alta else "baixa",
            "adx_1h": round(leitura["1h"]["adx"], 1) if leitura["1h"]["adx"] else None,
            "rsi_15m": round(rsi_15m, 1) if rsi_15m else None,
            "vwap_dia": round(vwap, 2) if vwap else None,
            "funding_pct": funding,
        },
    }
    return sinal, motivos


# ----------------------------------------------------------------------------
# Backtest em histórico (1h, sem olhar o futuro, com custos)
# ----------------------------------------------------------------------------

def backtest(candles_1h, candles_4h):
    """
    Reexecuta a lógica central no passado: tendência maior aproximada pela
    EMA50 do 4h vigente em cada barra de 1h; regime por ADX 1h; entrada no
    fechamento seguinte ao gatilho; stop 1,5×ATR; alvo 1,5R; máx. 48h.
    Custos: taxa+slippage dos dois lados. Resultado em R (risco por trade).
    """
    fechamentos = [c["close"] for c in candles_1h]
    ema21 = ema(fechamentos, 21)
    ema50 = ema(fechamentos, 50)
    rsi_serie = rsi(fechamentos)
    atr_serie = atr(candles_1h)
    adx_serie = adx(candles_1h)
    fech_4h = [c["close"] for c in candles_4h]
    ema50_4h = ema(fech_4h, 50)
    tempos_4h = [c["t"] for c in candles_4h]

    def tendencia_4h_em(t_ms):
        # último candle 4h já fechado antes de t_ms
        idx = None
        for j, t in enumerate(tempos_4h):
            if t + 4 * 3600_000 <= t_ms:
                idx = j
            else:
                break
        if idx is None or ema50_4h[idx] is None:
            return None
        preco4 = fech_4h[idx]
        ema21_4h = ema(fech_4h[:idx + 1], 21)[-1]
        if ema21_4h and preco4 > ema21_4h > ema50_4h[idx]:
            return "alta"
        if ema21_4h and preco4 < ema21_4h < ema50_4h[idx]:
            return "baixa"
        return "neutra"

    trades = []
    i = 120  # aquecimento dos indicadores
    while i < len(candles_1h) - 1:
        c = candles_1h[i]
        if None in (ema21[i], ema50[i], rsi_serie[i], atr_serie[i], adx_serie[i]):
            i += 1
            continue
        tend_1h = ("alta" if c["close"] > ema21[i] > ema50[i]
                   else "baixa" if c["close"] < ema21[i] < ema50[i] else "neutra")
        tend_maior = tendencia_4h_em(c["t"])
        if tend_maior not in ("alta", "baixa") or tend_1h != tend_maior:
            i += 1
            continue
        direcao = "long" if tend_maior == "alta" else "short"
        sdir = 1 if direcao == "long" else -1
        lateral = adx_serie[i] <= 20
        # gatilho simplificado e fiel ao espírito da estratégia:
        perto_ema = abs(c["close"] / ema21[i] - 1) * 100 <= 0.6
        momentum = (rsi_serie[i] >= 50) if direcao == "long" else (rsi_serie[i] <= 50)
        extremo = (rsi_serie[i] > 72) if direcao == "long" else (rsi_serie[i] < 28)
        if lateral:
            # reversão à média: RSI extremo na direção contrária ao movimento
            gatilho = (rsi_serie[i] <= 38) if direcao == "long" else (rsi_serie[i] >= 62)
        else:
            gatilho = perto_ema and momentum and not extremo
        if not gatilho:
            i += 1
            continue
        entrada = candles_1h[i + 1]["open"]
        stop = entrada - sdir * 1.5 * atr_serie[i]
        risco = abs(entrada - stop)
        alvo = entrada + sdir * (1.0 * risco if lateral else 1.5 * risco)
        saida = motivo = None
        fim = min(i + 49, len(candles_1h))
        for j in range(i + 1, fim):
            cj = candles_1h[j]
            if sdir == 1:
                if cj["low"] <= stop:
                    saida, motivo = stop, "stop"
                    break
                if cj["high"] >= alvo:
                    saida, motivo = alvo, "alvo"
                    break
            else:
                if cj["high"] >= stop:
                    saida, motivo = stop, "stop"
                    break
                if cj["low"] <= alvo:
                    saida, motivo = alvo, "alvo"
                    break
        if saida is None:
            saida, motivo = candles_1h[fim - 1]["close"], "tempo"
        bruto = sdir * (saida - entrada)
        custos = entrada * 2 * (TAXA_POR_LADO + SLIPPAGE_POR_LADO)
        r = (bruto - custos) / risco
        trades.append({"em": datetime.fromtimestamp(c["t"] / 1000, timezone.utc).isoformat(),
                       "direcao": direcao, "regime": "lateral" if lateral else "tendência",
                       "resultado_r": round(r, 3), "motivo_saida": motivo})
        i = fim  # um trade por vez, sem sobrepor

    rs = [t["resultado_r"] for t in trades]
    vitorias = [r for r in rs if r > 0]
    derrotas = [r for r in rs if r <= 0]
    capital = pico = dd = 0.0
    for r in rs:
        capital += r
        pico = max(pico, capital)
        dd = max(dd, pico - capital)
    dias = (candles_1h[-1]["t"] - candles_1h[0]["t"]) / 86400_000 if candles_1h else 0
    return {
        "periodo_dias": round(dias, 1),
        "timeframe": "1h (tendência maior 4h)",
        "trades": len(trades),
        "taxa_acerto_pct": round(100 * len(vitorias) / len(rs), 1) if rs else None,
        "resultado_total_r": round(sum(rs), 2) if rs else 0.0,
        "expectativa_r": round(sum(rs) / len(rs), 3) if rs else None,
        "profit_factor": (round(sum(vitorias) / abs(sum(derrotas)), 2)
                          if derrotas and sum(derrotas) != 0 else None),
        "drawdown_max_r": round(dd, 2),
        "custos": "taxa 0,10% + slippage 0,05% por lado",
        "ultimos_trades": trades[-10:],
        "executado_em": datetime.now(timezone.utc).isoformat(),
        "aviso": "Backtest é simulação no passado com regras simplificadas; "
                 "não garante resultado futuro.",
    }


# ----------------------------------------------------------------------------
# Análise completa + relatório
# ----------------------------------------------------------------------------

def analisar():
    candles_por_tf = {tf: obter_klines(SYMBOL, tf, 300) for tf in TIMEFRAMES}
    leitura = {tf: analisar_timeframe(candles_por_tf[tf]) for tf in TIMEFRAMES}
    derivativos = obter_derivativos()
    dominancia = obter_dominancia_btc()
    sentimento = obter_fear_and_greed()
    alts = forca_relativa_alts(candles_por_tf["1d"])
    sr = suporte_resistencia(candles_por_tf["1h"])
    vwap = vwap_do_dia(candles_por_tf["15m"])
    momentum = momentum_intradiario(candles_por_tf["1h"], candles_por_tf["15m"], sentimento)
    return {
        "candles": candles_por_tf, "leitura": leitura,
        "derivativos": derivativos, "dominancia": dominancia,
        "sentimento": sentimento, "alts": alts, "sr": sr, "vwap": vwap, "momentum": momentum,
        "preco": leitura["1h"]["preco"],
    }


def _fmt(v, casas=2):
    if v is None:
        return "indisponível"
    return f"{v:,.{casas}f}".replace(",", "X").replace(".", ",").replace("X", ".")


def montar_mensagem(a, sinal, motivos, reg):
    leitura = a["leitura"]
    stats = estatisticas(reg)
    linhas_mtf = []
    for tf in TIMEFRAMES:
        l = leitura[tf]
        seta = {"alta": "🟢 alta", "baixa": "🔴 baixa", "neutra": "⚪ neutra"}[l["tendencia"]]
        linhas_mtf.append(f"{tf}: {seta} · {l['regime']} (ADX {_fmt(l['adx'], 0)}) · RSI {_fmt(l['rsi'], 0)}")
    deriv = a["derivativos"]
    if deriv["funding_rate_pct"] is not None or deriv["open_interest_usd"] is not None:
        liq = deriv.get("liquidacoes_1h") or {}
        deriv_txt = (f"Funding {_fmt(deriv['funding_rate_pct'], 3)}% · "
                     f"OI US$ {_fmt((deriv['open_interest_usd'] or 0) / 1e9, 2)} bi"
                     + (f" · Liquidações 1h: longs US$ {_fmt(liq.get('longs_usd', 0) / 1e6, 2)} mi / "
                        f"shorts US$ {_fmt(liq.get('shorts_usd', 0) / 1e6, 2)} mi" if liq else "")
                     + f" ({deriv['fonte']})")
    else:
        deriv_txt = "indisponível nesta leitura (fontes públicas sem resposta)"
    dom = a["dominancia"]
    dom_txt = f"{_fmt(dom['btc_pct'], 1)}%" if dom else "indisponível"
    fortes = [x for x in a["alts"] if x["vs_btc_7d_pp"] is not None][:3]
    fortes_txt = ", ".join(f"{x['ativo']} {x['vs_btc_7d_pp']:+.1f}pp" for x in fortes) or "—"
    sent = a["sentimento"]
    sent_txt = f"{sent['valor']} ({sent['rotulo']})" if sent else "indisponível"
    sr = a["sr"]
    sup = f"US$ {_fmt(sr['suporte']['preco'], 0)}" if sr["suporte"] else "—"
    res = f"US$ {_fmt(sr['resistencia']['preco'], 0)}" if sr["resistencia"] else "—"

    if sinal:
        p = sinal["posicao"] or {}
        sinal_txt = (
            f"🎯 <b>SINAL {sinal['direcao'].upper()}</b> (score {sinal['score']})\n"
            f"Entrada US$ {_fmt(sinal['entrada'])} · Stop US$ {_fmt(sinal['stop'])} · "
            f"Alvo US$ {_fmt(sinal['alvo'])} ({sinal['rr_alvo']}R) · Alvo 2 US$ {_fmt(sinal['alvo2'])}\n"
            f"Posição p/ risco de {RISCO_PCT:g}%: {p.get('quantidade_btc', '—')} BTC "
            f"(US$ {_fmt(p.get('nocional_usd'))}, risco US$ {_fmt(p.get('risco_usd'))})\n"
            + "\n".join(f"• {m}" for m in sinal["motivos"]))
    else:
        sinal_txt = "🎯 <b>Sem sinal agora</b> — " + "; ".join(motivos)

    bt = reg.get("backtest") or {}
    bt_txt = (f"Backtest {bt.get('periodo_dias', '—')}d: {bt.get('trades', '—')} trades, "
              f"acerto {bt.get('taxa_acerto_pct', '—')}%, {bt.get('resultado_total_r', '—')}R "
              f"(passado, sem garantia)") if bt else "Backtest: —"

    return f"""📡 <b>RADARCRIPTO — O mercado no seu radar</b>

📌 <b>BTC/USDT:</b> US$ {_fmt(a['preco'])} · Medo &amp; Ganância: {sent_txt}
🌡️ <b>Momento:</b> {a['momentum']['rotulo']} (score {a['momentum']['score']:+.0f}) · 1h {a['momentum']['variacao_1h_pct']:+.2f}% · 4h {a['momentum']['variacao_4h_pct']:+.2f}% · 24h {a['momentum']['variacao_24h_pct']:+.2f}% · volume {a['momentum']['volume_relativo_1h']}x
🧭 <b>Multi-timeframe</b> (sinal só a favor do diário+4h):
{chr(10).join(linhas_mtf)}
🧱 Suporte {sup} · Resistência {res} · VWAP do dia US$ {_fmt(a['vwap'], 0)}
📐 Derivativos: {deriv_txt}
👑 Dominância BTC: {dom_txt} · Alts mais fortes vs BTC (7d): {fortes_txt}

{sinal_txt}

🛡️ Risco: {RISCO_PCT:g}%/sinal, stop sempre, pausa se perder {LIMITE_PERDA_DIA_PCT:g}% no dia.
📒 Sinais registrados: {stats['encerrados']} encerrados ({stats['resultado_total_r']}R, acerto {stats['taxa_acerto_pct'] if stats['taxa_acerto_pct'] is not None else '—'}%), {stats['abertos']} abertos · hoje {stats['resultado_hoje_r']}R.
{bt_txt}

🌐 <a href="https://liberdadedestino.github.io/cripto-agente/">Dashboard RadarCripto</a>
⚠️ Leitura por indicadores, não é recomendação de investimento. Sem promessa de lucro."""


def enviar_telegram(mensagem):
    if not TELEGRAM_TOKEN or not TELEGRAM_CHAT_ID:
        raise RuntimeError("Defina TELEGRAM_BOT_TOKEN e TELEGRAM_CHAT_ID no ambiente "
                           "(secrets do GitHub Actions). Nada foi enviado.")
    resp = requests.post(f"https://api.telegram.org/bot{TELEGRAM_TOKEN}/sendMessage",
                         json={"chat_id": TELEGRAM_CHAT_ID, "text": mensagem,
                               "parse_mode": "HTML", "disable_web_page_preview": True},
                         timeout=15)
    try:
        resultado = resp.json()
    except ValueError:
        resultado = {}
    if resp.status_code != 200 or not resultado.get("ok"):
        # Só código/descrição do erro; nunca token nem chat id.
        raise RuntimeError(f"Telegram recusou o envio: HTTP {resp.status_code} "
                           f"{resultado.get('description', '')}".strip())
    print("Alerta enviado com sucesso!")


def executar(enviar=True, registrar=True):
    a = analisar()
    reg = carregar_registro()
    avaliar_sinais_abertos(reg, a["candles"]["5m"])
    invalidados = invalidar_sinais_contra_momentum(reg, a["preco"], a["momentum"])
    if invalidados:
        print(f"Sinais invalidados por momentum contrário: {invalidados}")
    sinal, motivos = gerar_sinal(a["leitura"], a["candles"], a["derivativos"], reg, a["momentum"])
    if sinal:
        reg["sinais"].append(sinal)
    # backtest a cada execução (1000 candles 1h ≈ 41 dias)
    try:
        bt_candles_1h = obter_klines(SYMBOL, "1h", 1000)
        bt_candles_4h = obter_klines(SYMBOL, "4h", 500)
        reg["backtest"] = backtest(bt_candles_1h, bt_candles_4h)
    except Exception as e:
        print(f"Aviso: backtest não rodou ({e}); mantendo o anterior.", file=sys.stderr)
    reg["estatisticas"] = estatisticas(reg)
    pausado, _ = limite_diario_atingido(reg)
    reg["estado"] = {
        "preco_btc": round(a["preco"], 2),
        "regime_1h": a["leitura"]["1h"]["regime"],
        "tendencia_maior": ("alta" if a["leitura"]["1d"]["tendencia"] == "alta"
                            and a["leitura"]["4h"]["tendencia"] == "alta"
                            else "baixa" if a["leitura"]["1d"]["tendencia"] == "baixa"
                            and a["leitura"]["4h"]["tendencia"] == "baixa" else "sem alinhamento"),
        "sinais_pausados_hoje": pausado,
        "momentum": a["momentum"],
        "sentimento": a["sentimento"],
        "banca_referencia_usd": BANCA_USD,
        "risco_por_sinal_pct": RISCO_PCT,
        "limite_perda_dia_pct": LIMITE_PERDA_DIA_PCT,
    }
    # mantém o arquivo enxuto: últimos 500 sinais
    reg["sinais"] = reg["sinais"][-500:]
    if registrar:
        salvar_registro(reg)
    mensagem = montar_mensagem(a, sinal, motivos, reg)
    if enviar:
        enviar_telegram(mensagem)
    else:
        print(mensagem.replace("<b>", "").replace("</b>", ""))
    return sinal, reg


if __name__ == "__main__":
    if "--backtest" in sys.argv:
        resultado = backtest(obter_klines(SYMBOL, "1h", 1000),
                             obter_klines(SYMBOL, "4h", 500))
        print(json.dumps(resultado, ensure_ascii=False, indent=1))
    elif "--dry-run" in sys.argv:
        try:
            executar(enviar=False, registrar="--no-write" not in sys.argv)
        except Exception as e:
            print(f"Erro na análise: {e}", file=sys.stderr)
            sys.exit(1)
    elif "--once" in sys.argv:
        # Modo agendado (GitHub Actions): roda uma vez e sai.
        # Falha => exit 1, para a execução ficar vermelha em vez de verde muda.
        try:
            executar(enviar=True, registrar=True)
            try:
                import sentimento
                sentimento.main()
            except Exception:
                pass  # sentimento nunca derruba o bot
        except Exception as e:
            print(f"Erro ao disparar alerta: {e}", file=sys.stderr)
            sys.exit(1)
    else:
        while True:
            try:
                executar(enviar=True, registrar=True)
                try:
                    import sentimento
                    sentimento.main()
                except Exception:
                    pass  # sentimento nunca derruba o bot
            except Exception as e:
                print(f"Erro ao disparar alerta: {e}", file=sys.stderr)
            time.sleep(3600)
