"""Teste de ponta a ponta (manual) do `coletar` contra a prévia local: front na 8101, dados congelados na 8096, API na 8100.
As operações vêm do motor único real (POST /api/compass/operacoes na 8100). Precisa de playwright, chromium e de uma conta admin de teste:
  MW_BOT_EMAIL / MW_BOT_PASSWORD (crie com POST /api/v1/admin/users na API local; nunca use a conta de uso diário).
Uso: MW_BOT_EMAIL=... MW_BOT_PASSWORD=... python tests/e2e/coleta_local.py [pasta-de-saida]
"""
import pathlib, sys
sys.path.insert(0, str(__import__("pathlib").Path(__file__).resolve().parents[2]))
from scripts import marketing_drafts as md

DATE = "2026-11-25"
import os
api = md.Api("http://127.0.0.1:8100", os.environ["MW_BOT_EMAIL"], os.environ["MW_BOT_PASSWORD"])

out = pathlib.Path(sys.argv[1] if len(sys.argv) > 1 else "/tmp/coleta-local")
for line in md.coletar("http://127.0.0.1:8101", api, DATE, out):
    print(line)
for a in ("WIN", "WDO"):
    legenda = (out / a / "legenda.txt").read_text()
    print("----", a, "card.png bytes:", (out / a / "card.png").stat().st_size)
    print(legenda[:700])
    print("build_caption ok:", bool(md.build_caption(legenda, a)))
