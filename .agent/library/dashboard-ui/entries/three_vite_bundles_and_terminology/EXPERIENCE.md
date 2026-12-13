# Build dos 3 Bundles Vite e Terminologia Estrita Magic Walls

- id: `three_vite_bundles_and_terminology`
- domain: `dashboard-ui`
- tags: vite, ui, terminologia, magic-walls
- verdict: `helped`

## What each edit did
- component: regime-dashboard/src/** + build-publico.mjs
  change: Build completo dos 3 alvos (dist, dist-publico, dist-publico-5176) e sanitizacao de termos e paleta Ink Azul
  observed: Evita bundle publico desatualizado em 5176 e mantem 0 erros visuais/console no painel https://walls.css-pro.com.br/
  verdict: helped

## Transferable lesson
- **cue**: Sempre que editar componentes React/CSS em regime-dashboard/src/
- **lesson**: Reconstruir os 3 bundles Vite (dist, dist-publico, dist-publico-5176), respeitar Ink Azul anti-slop e usar apenas Divergencia, FORTE/MEDIA/LEVE/MID e Janela Fluxo
- **evidence**: Checklist de deploy verificado com browser subagent (0 console/network errors)
- **confidence**: high
- **scope**: procedure
