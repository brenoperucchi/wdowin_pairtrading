# Causal Research Harness Run — `20261204_085019`

- **Champion BASE**: `WYK80_DELTA20_WALL_F15`
- **Decision**: **`KEEP_BASE`** (`BASE`)
- **Reason**: No candidate beat BASE across full promotion_gate (DOM_WYK75_D25: m_pos=10 < 11; DOM_WYK90_D10: m_pos=10 < 11; INV_TP15R: d_ret_dd_pct=-6.10% < +3.0%)

## Contrastive Results (Primary Wall TP vs BASE + Ref 1.5R)

| Label | Dim | N | PF_L | Liq (R$) | DD (R$) | Ret/DD | dRet/DD% | M+ | Gate | 1.5R PF / Ret/DD | Verdict | Time |
|---|---|---:|---:|---:|---:|---:|---:|---:|---|---|---|---:|
| `BASE` | `BASE` | 344 | 1.54 | +6468 | -482 | 13.42x | +0.00% | 10/12 | PASS | 1.64 / 12.60x | `no_observed_effect` | 0.38s |
| `DOM_WYK75_D25` | `DOM` | 344 | 1.55 | +6543 | -495 | 13.22x | -1.50% | 10/12 | PASS | 1.65 / 12.73x | `hurt` | 0.39s |
| `DOM_WYK90_D10` | `DOM` | 345 | 1.53 | +6390 | -482 | 13.26x | -1.21% | 10/12 | PASS | 1.62 / 12.36x | `hurt` | 0.39s |
| `INV_TP15R` | `INV` | 344 | 1.64 | +7447 | -591 | 12.60x | -6.10% | 12/12 | PASS | 1.64 / 12.60x | `hurt` | 1.02s |
