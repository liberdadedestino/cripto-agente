#!/usr/bin/env python3
"""Sentimento das manchetes cripto (RadarCripto) — só stdlib, sem chave/custo.

Lê RSS públicos, pontua o viés das manchetes recentes (-100 vendedor a
+100 comprador) e grava sentimento.json. A seção manual "leitura_x"
(Leitura do X via Grok, atualizada à mão) é PRESERVADA a cada execução.
Se uma fonte falhar, segue com as demais; se todas falharem, mantém o
último viés conhecido e marca as fontes com erro.
"""
import json
import os
import re
import sys
import urllib.request
import xml.etree.ElementTree as ET
from datetime import datetime, timezone

BASE = os.path.dirname(os.path.abspath(__file__))
SAIDA = os.path.join(BASE, "sentimento.json")

FONTES = [
    ("CoinDesk", "https://www.coindesk.com/arc/outboundfeeds/rss/"),
    ("Cointelegraph", "https://cointelegraph.com/rss"),
    ("Cointelegraph Brasil", "https://br.cointelegraph.com/rss"),
    ("Livecoins", "https://livecoins.com.br/feed/"),
    ("Portal do Bitcoin", "https://portaldobitcoin.uol.com.br/feed/"),
]

POSITIVAS = [
    "rally", "surge", "soars", "jumps", "gains", "bullish", "breakout",
    "record high", "all-time high", "ath", "inflows", "approval", "approved",
    "adoption", "partnership", "upgrade", "accumulation", "buying",
    "alta", "sobe", "dispara", "recorde", "máxima", "aprovado", "aprovação",
    "adoção", "parceria", "acumulação", "compra", "otimismo", "recuperação",
]
NEGATIVAS = [
    "crash", "plunge", "plunges", "drops", "falls", "bearish", "selloff",
    "sell-off", "liquidations", "liquidated", "hack", "hacked", "exploit",
    "ban", "lawsuit", "fraud", "scam", "outflows", "fear", "warning",
    "queda", "cai", "despenca", "liquidações", "liquidação", "ataque",
    "proibição", "fraude", "golpe", "medo", "alerta", "prejuízo", "perde",
]

LEITURA_X_PADRAO = {
    "atualizado_em": "2026-12-28T13:31:00+00:00",
    "resumo": (
        "Sentimento vendedor/bearish no X: BTC abaixo de US$ 48 mil "
        "(mínima ~US$ 47,6 mil), liquidações de longs, whale com short de "
        "~US$ 73 milhões em BTC (13x) e o ataque dos EUA a Cuba pressionando "
        "ativos de risco, com liquidez fina de fim de ano."
    ),
    "fonte": "Leitura manual do X via Grok (não é ao vivo)",
}


def baixar(url, timeout=15):
    req = urllib.request.Request(url, headers={"User-Agent": "RadarCripto/1.0"})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return r.read()


def titulos_rss(xml_bytes, limite=15):
    raiz = ET.fromstring(xml_bytes)
    titulos = []
    for item in raiz.iter("item"):
        t = item.findtext("title")
        if t:
            titulos.append(re.sub(r"\s+", " ", t).strip())
        if len(titulos) >= limite:
            break
    return titulos


def pontuar(titulo):
    texto = titulo.lower()
    pos = sum(1 for p in POSITIVAS if p in texto)
    neg = sum(1 for n in NEGATIVAS if n in texto)
    return pos - neg


def rotulo(score):
    if score <= -35:
        return "vendedor forte"
    if score < -10:
        return "vendedor"
    if score <= 10:
        return "neutro"
    if score < 35:
        return "comprador"
    return "comprador forte"


def coletar():
    manchetes = []
    fontes_ok, fontes_erro = [], []
    for nome, url in FONTES:
        try:
            for titulo in titulos_rss(baixar(url)):
                manchetes.append({"fonte": nome, "titulo": titulo,
                                  "pontos": pontuar(titulo)})
            fontes_ok.append(nome)
        except Exception as e:  # degrada com elegância
            fontes_erro.append({"fonte": nome, "erro": type(e).__name__})
    return manchetes, fontes_ok, fontes_erro


def main():
    anterior = {}
    if os.path.exists(SAIDA):
        try:
            with open(SAIDA, encoding="utf-8") as f:
                anterior = json.load(f)
        except Exception:
            anterior = {}

    manchetes, fontes_ok, fontes_erro = coletar()
    agora = datetime.now(timezone.utc).isoformat()

    if manchetes:
        # score -100..+100: média de pontos por manchete, saturando em ±2
        media = sum(m["pontos"] for m in manchetes) / len(manchetes)
        score = max(-100, min(100, round(media * 50)))
        vies = {
            "score": score,
            "rotulo": rotulo(score),
            "manchetes_avaliadas": len(manchetes),
            "positivas": sum(1 for m in manchetes if m["pontos"] > 0),
            "negativas": sum(1 for m in manchetes if m["pontos"] < 0),
            "neutras": sum(1 for m in manchetes if m["pontos"] == 0),
            "destaques": sorted(manchetes, key=lambda m: abs(m["pontos"]),
                                reverse=True)[:5],
            "atualizado_em": agora,
        }
    else:  # todas as fontes falharam: mantém o último viés conhecido
        vies = anterior.get("vies_manchetes") or {
            "score": None, "rotulo": "sem dados", "manchetes_avaliadas": 0,
            "atualizado_em": agora,
        }

    dados = {
        "versao": 1,
        "atualizado_em": agora,
        "vies_manchetes": vies,
        "fontes_ok": fontes_ok,
        "fontes_erro": fontes_erro,
        # seção MANUAL: preservada intacta pelo bot horário
        "leitura_x": anterior.get("leitura_x") or LEITURA_X_PADRAO,
        "aviso": "Leitura de contexto, não recomendação de investimento.",
    }
    with open(SAIDA, "w", encoding="utf-8") as f:
        json.dump(dados, f, ensure_ascii=False, indent=1)
    # O workflow horário commita só sinais.json: injeta o painel nele
    # para o viés atualizar de hora em hora sem editar o workflow.
    try:
        caminho_sinais = os.path.join(BASE, "sinais.json")
        with open(caminho_sinais, encoding="utf-8") as f:
            sinais = json.load(f)
        sinais["sentimento_painel"] = dados
        with open(caminho_sinais, "w", encoding="utf-8") as f:
            json.dump(sinais, f, ensure_ascii=False, indent=1)
    except Exception:
        pass  # sentimento.json já foi gravado; painel degrada pra ele
    print(f"sentimento.json: score={vies.get('score')} "
          f"({vies.get('rotulo')}), {len(manchetes)} manchetes, "
          f"fontes ok={fontes_ok}, erro={[e['fonte'] for e in fontes_erro]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
