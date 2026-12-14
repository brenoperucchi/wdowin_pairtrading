"""Teste de ponta a ponta (manual) do `coletar` contra a prévia local: front na 8101, dados congelados na 8096, API na 8100.
O motor de divergências é simulado (na prévia local ele responde 500). Precisa de playwright, chromium e de uma conta admin de teste:
  MW_BOT_EMAIL / MW_BOT_PASSWORD (crie com POST /api/v1/admin/users na API local; nunca use a conta de uso diário).
Uso: MW_BOT_EMAIL=... MW_BOT_PASSWORD=... python tests/e2e/coleta_local.py [pasta-de-saida]
"""
import json, pathlib, sys, urllib.request
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2]))
from scripts import marketing_drafts as md

DATE = "2026-11-25"
d = json.load(urllib.request.urlopen(f"http://127.0.0.1:8096/api/compass/etapa1?date_str={DATE}"))

def fake_divs(asset):
    bars = [p for p in d[asset]["caminho_a"]["m5_dealer_vs_flow_series"] if not p.get("is_prev_day")]
    n = len(bars)
    def mk(i, dirn):
        b = bars[i]
        return {"dir": dirn, "f1_time": bars[i - 6]["time"], "f1_px": bars[i - 6]["close"], "f1_wave": -100 * dirn,
                "f2_time": bars[i - 2]["time"], "f2_px": bars[i - 2]["close"], "f2_wave": -60 * dirn,
                "conf_time": bars[i - 1]["time"], "trigger_time": b["time"], "trigger_kind": "BREAK", "anchor": "WALL"}
    return [mk(int(n * 0.25), 1), mk(int(n * 0.5), -1), mk(int(n * 0.75), 1)]

def prepare(ctx):
    def handler(route):
        body = json.loads(route.request.post_data or "{}")
        route.fulfill(status=200, content_type="application/json", body=json.dumps({"ok": True, "divergences": fake_divs(body.get("asset", "WIN"))}))
    ctx.route("**/api/compass/divergencias_motor", handler)

import os
api = md.Api("http://127.0.0.1:8100", os.environ["MW_BOT_EMAIL"], os.environ["MW_BOT_PASSWORD"])

out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/coleta-local")
for line in md.coletar("http://127.0.0.1:8101", api, DATE, out, prepare=prepare):
    print(line)
for a in ("WIN", "WDO"):
    legenda = (out / a / "legenda.txt").read_text()
    print("----", a, "card.png bytes:", (out / a / "card.png").stat().st_size)
    print(legenda[:700])
    print("build_caption ok:", bool(md.build_caption(legenda, a)))
