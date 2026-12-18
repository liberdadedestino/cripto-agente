#!/usr/bin/env python3
"""RadarCripto — módulo de memecoins (somente monitoramento/alerta).

Monitora pools em alta (GeckoTerminal, API pública gratuita) e cruza com os
tokens impulsionados no DexScreener. Aplica filtros anti-rug e selo de risco.
NÃO compra, NÃO vende, NÃO assina nada: é leitura informativa para o Luiz
decidir. Sem promessa de lucro — memecoin é o segmento mais arriscado do
cripto e a maioria dos lançamentos vai a zero.

Uso:
    python3 memecoins.py            # ranking em texto
    python3 memecoins.py --json     # JSON (para dashboard/Telegram)
    python3 memecoins.py --min-liq 100000 --top 15

Somente biblioteca padrão. Falha de API = erro honesto, sem número inventado.
"""
from __future__ import annotations

import argparse
import json
import sys
import urllib.request
from datetime import datetime, timezone

GT_TRENDING = "https://api.geckoterminal.com/api/v2/networks/trending_pools?page={page}"
DEX_BOOSTS = "https://api.dexscreener.com/token-boosts/top/v1"
UA = {"User-Agent": "RadarCripto/2.0 (+https://liberdadedestino.github.io/cripto-agente/)",
      "Accept": "application/json"}

# Ativos "sérios"/stablecoins que não são memecoin — fora do radar.
EXCLUIR = {"ETH", "SOL", "BTC", "WBTC", "USDT", "USDC", "DAI", "BNB", "WETH",
           "WSOL", "MATIC", "POL", "AVAX", "LINK", "XRP", "ADA", "DOGE", "SHIB"}

# Filtros anti-rug (padrões; ajustáveis por CLI)
LIQ_MINIMA = 50_000        # US$ de liquidez (reserva) mínima para listar
VOL_LIQ_ALERTA = 10        # volume 24h / liquidez acima disso = giro suspeito
VOL_LIQ_EXTREMO = 25
FDV_LIQ_ALERTA = 50        # FDV / liquidez: papel sem lastro


def _get_json(url: str, timeout: int = 20):
    req = urllib.request.Request(url, headers=UA)
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.loads(r.read().decode("utf-8"))


def _f(v, default=0.0):
    try:
        return float(v)
    except (TypeError, ValueError):
        return default


def idade_horas(pool_created_at: str | None) -> float | None:
    if not pool_created_at:
        return None
    try:
        dt = datetime.fromisoformat(pool_created_at.replace("Z", "+00:00"))
        return max(0.0, (datetime.now(timezone.utc) - dt).total_seconds() / 3600)
    except ValueError:
        return None


def avaliar_risco(p: dict) -> tuple[int, str, list[str]]:
    """Score de risco 0 (menor) a 100 (extremo) + selo + motivos."""
    risco, motivos = 0, []
    liq, vol = p["liquidez_usd"], p["volume_24h_usd"]
    idade, fdv = p["idade_horas"], p["fdv_usd"]
    ratio = vol / liq if liq else 999

    if liq < LIQ_MINIMA:
        risco += 35; motivos.append(f"liquidez fina (US$ {liq:,.0f})")
    elif liq < 150_000:
        risco += 18; motivos.append("liquidez modesta")
    elif liq < 500_000:
        risco += 8
    if ratio > VOL_LIQ_EXTREMO:
        risco += 30; motivos.append(f"volume {ratio:.0f}x a liquidez (wash/manipulação?)")
    elif ratio > VOL_LIQ_ALERTA:
        risco += 18; motivos.append(f"volume {ratio:.1f}x a liquidez")
    elif ratio > 5:
        risco += 8
    if idade is None:
        risco += 10; motivos.append("idade do par desconhecida")
    elif idade < 1:
        risco += 30; motivos.append("par com menos de 1h (rug clássico)")
    elif idade < 24:
        risco += 20; motivos.append("par com menos de 24h")
    elif idade < 24 * 7:
        risco += 10; motivos.append("par com menos de 7 dias")
    if fdv and liq and fdv / liq > FDV_LIQ_ALERTA:
        risco += 15; motivos.append(f"FDV {fdv/liq:.0f}x a liquidez (sem lastro)")
    if abs(p["variacao_24h_pct"]) > 500:
        risco += 15; motivos.append("variação 24h extrema (topo provável)")
    elif abs(p["variacao_24h_pct"]) > 200:
        risco += 8
    if p["traders_24h"] and p["traders_24h"] < 100:
        risco += 12; motivos.append("poucos traders únicos")
    if p["impulsionado_dexscreener"]:
        risco += 5; motivos.append("boost pago no DexScreener (marketing, não mérito)")

    risco = min(100, risco)
    selo = ("EXTREMO" if risco >= 65 else "ALTO" if risco >= 45
            else "MODERADO" if risco >= 25 else "MENOR*")
    return risco, selo, motivos


def qualidade(p: dict) -> float:
    """Ranking: liquidez + traders + idade, penalizado pelo risco."""
    import math
    base = (math.log10(max(p["liquidez_usd"], 1)) * 20
            + math.log10(max(p["traders_24h"], 1)) * 10
            + min((p["idade_horas"] or 0) / 24, 30))
    return round(base - p["risco_score"] * 0.8, 1)


def coletar(paginas: int = 3) -> list[dict]:
    boosts = set()
    try:
        for b in _get_json(DEX_BOOSTS):
            if b.get("tokenAddress"):
                boosts.add(str(b["tokenAddress"]).lower())
    except Exception:
        pass  # cruzamento é opcional; GeckoTerminal é a fonte principal

    pools, vistos = [], set()
    for page in range(1, paginas + 1):
        data = _get_json(GT_TRENDING.format(page=page)).get("data", [])
        for item in data:
            a = item.get("attributes", {})
            nome = (a.get("name") or "").strip()
            simbolo = nome.split("/")[0].strip().upper().lstrip("$")
            if not simbolo or simbolo in EXCLUIR:
                continue
            rede = (item.get("relationships", {}).get("network", {})
                    .get("data", {}).get("id", "?"))
            chave = (rede, a.get("address"))
            if chave in vistos:
                continue
            vistos.add(chave)
            tx24 = (a.get("transactions") or {}).get("h24") or {}
            base_id = (item.get("relationships", {}).get("base_token", {})
                       .get("data", {}).get("id", ""))
            token_addr = base_id.split("_", 1)[-1].lower()
            p = {
                "simbolo": simbolo,
                "par": nome,
                "rede": rede,
                "preco_usd": _f(a.get("base_token_price_usd")),
                "liquidez_usd": _f(a.get("reserve_in_usd")),
                "volume_24h_usd": _f((a.get("volume_usd") or {}).get("h24")),
                "variacao_24h_pct": _f((a.get("price_change_percentage") or {}).get("h24")),
                "variacao_1h_pct": _f((a.get("price_change_percentage") or {}).get("h1")),
                "fdv_usd": _f(a.get("fdv_usd")) or None,
                "idade_horas": idade_horas(a.get("pool_created_at")),
                "compras_24h": tx24.get("buys") or 0,
                "vendas_24h": tx24.get("sells") or 0,
                "traders_24h": tx24.get("unique_traders") or 0,
                "impulsionado_dexscreener": token_addr in boosts,
                "url": f"https://www.geckoterminal.com/{rede}/pools/{a.get('address','')}",
            }
            p["vol_liq_ratio"] = round(p["volume_24h_usd"] / p["liquidez_usd"], 2) \
                if p["liquidez_usd"] else None
            risco, selo, motivos = avaliar_risco(p)
            p.update(risco_score=risco, selo_risco=selo, motivos=motivos)
            p["qualidade"] = qualidade(p)
            pools.append(p)
    return pools


def main() -> int:
    ap = argparse.ArgumentParser(description="Radar de memecoins (informativo)")
    ap.add_argument("--json", action="store_true")
    ap.add_argument("--min-liq", type=float, default=LIQ_MINIMA)
    ap.add_argument("--top", type=int, default=15)
    ap.add_argument("--paginas", type=int, default=3)
    args = ap.parse_args()

    try:
        pools = coletar(args.paginas)
    except Exception as e:  # falha honesta
        print(f"ERRO ao consultar GeckoTerminal: {e}", file=sys.stderr)
        return 1

    listados = [p for p in pools if p["liquidez_usd"] >= args.min_liq]
    listados.sort(key=lambda p: p["qualidade"], reverse=True)
    top = listados[: args.top]
    agora = datetime.now(timezone.utc).isoformat()

    if args.json:
        print(json.dumps({"gerado_em": agora, "fonte": "GeckoTerminal + DexScreener",
                          "aviso": "Informativo. Sem compra automática. *MENOR é relativo: memecoin é sempre alto risco.",
                          "total_analisados": len(pools), "memecoins": top},
                         ensure_ascii=False, indent=2))
        return 0

    print(f"🛰️ RadarCripto — memecoins em alta ({agora})")
    print(f"{len(pools)} pools analisados · {len(listados)} passaram no filtro de liquidez ≥ US$ {args.min_liq:,.0f}")
    print("Informativo apenas — sem compra automática. *MENOR é relativo.\n")
    for i, p in enumerate(top, 1):
        idade = (f"{p['idade_horas']:.0f}h" if p["idade_horas"] is not None
                 and p["idade_horas"] < 24 * 30 else
                 f"{(p['idade_horas'] or 0)/24:.0f}d" if p["idade_horas"] else "?")
        print(f"{i:2d}. ${p['simbolo']} ({p['rede']}) risco {p['selo_risco']} ({p['risco_score']}/100)")
        print(f"    liq US$ {p['liquidez_usd']:,.0f} · vol24h US$ {p['volume_24h_usd']:,.0f} "
              f"({p['vol_liq_ratio']}x liq) · 24h {p['variacao_24h_pct']:+.1f}% · idade {idade} "
              f"· traders {p['traders_24h']}")
        if p["motivos"]:
            print(f"    ⚠️ {'; '.join(p['motivos'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
