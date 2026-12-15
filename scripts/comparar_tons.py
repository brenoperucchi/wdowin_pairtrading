#!/usr/bin/env python3
"""Compara os três tons de legenda (sóbrio, equilibrado, chamativo) no gateway local.

Uso: python3 scripts/comparar_tons.py [--runs 2]
Lê a chave de MW_GATEWAY_KEY_FILE (padrão ~/.config/magicwalls-ks4/gateway-key.json) e nunca a imprime.
Mostra gancho e fechamento de cada tom e uma nota de parecença entre os tons (0 = diferentes, 1 = iguais).
"""
import argparse, os, pathlib, sys, difflib
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from cloud_saas import captions as C

SAMPLES = {
    "WIN 3 sinais": ("WIN",
        "Magic Walls — Resumo do pregão · Mini-Índice (WIN) (Seg, 14/12/2026)\n\n"
        "• #1 · 11:15 · C1 Compra (164.185) → +585 pts [Melhor pernada]\n"
        "• #2 · 11:58 · V2 Venda (164.470) → Stop -330 pts\n"
        "• #3 · 15:00 · C3 Compra (163.490) → +670 pts\n\n"
        "Total: 3 sinais (+925 pts na soma a favor, 1 stop (-330 pts))."),
    "WIN dia ruim": ("WIN",
        "Magic Walls — Resumo do pregão · Mini-Índice (WIN) (Qui, 26/11/2026)\n\n"
        "• #1 · 11:35 · X Venda (175.105) → Stop -250 pts\n"
        "• #2 · 13:10 · W Compra (174.500) → Stop -250 pts (Wall 174.250 às 13:20)\n\n"
        "Total: 2 sinais (2 stops (-500 pts))."),
    "WDO": ("WDO",
        "Magic Walls — Resumo do pregão · Mini-Dólar (WDO) (Sex, 12/12/2026)\n\n"
        "• #1 · 10:20 · C1 Compra (5.412) → +14,5 pts\n"
        "• #2 · 14:05 · V1 Venda (5.438) → 0 pts\n\n"
        "Total: 2 sinais (1 protegido >10 pts)."),
}

def sim(a, b):
    return difflib.SequenceMatcher(None, a.lower(), b.lower()).ratio()

def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--runs", type=int, default=1)
    a = ap.parse_args()
    cfg = C.GatewayConfig(
        url=os.environ.get("MW_GATEWAY_URL", "http://127.0.0.1:8080"),
        key_file=pathlib.Path(os.environ.get("MW_GATEWAY_KEY_FILE", os.path.expanduser("~/.config/magicwalls-ks4/gateway-key.json"))),
        project="magicwalls-ks4")
    scores = []
    for name, (asset, body) in SAMPLES.items():
        print(f"\n=== {name} ===")
        for run in range(a.runs):
            out = {}
            for tone in ("sobrio", "equilibrado", "chamativo"):
                try:
                    r = C.suggest(cfg, body, asset, tone)
                    out[tone] = (r["hook"], r["closing"])
                    print(f"[{tone:11}] {r['hook']}\n{'':14}{r['closing']}")
                except C.BridgeError as e:
                    print(f"[{tone:11}] ERRO {e.code}: {e.detail}")
            t = list(out)
            for i in range(len(t)):
                for j in range(i + 1, len(t)):
                    s = sim(" ".join(out[t[i]]), " ".join(out[t[j]]))
                    scores.append(s)
                    print(f"  parecença {t[i]}×{t[j]}: {s:.2f}")
    if scores:
        print(f"\nMédia de parecença entre tons: {sum(scores)/len(scores):.2f}")

if __name__ == "__main__":
    main()
