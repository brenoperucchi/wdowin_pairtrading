# -*- coding: utf-8 -*-
"""
research/generate_manual_figures.py
===================================
Gera as 5 figuras ilustrativas passo a passo do Manual Ilustrado Magic Walls & Radar Opções B3,
seguindo estritamente o padrão visual Ink Azul (fosco, sem emojis, sem glow/neon).
Salva em `C:/Users/ryzen/.gemini/antigravity/brain/<conv>/` e em `docs/manual_figures/`.
"""

from __future__ import annotations

import os
import shutil

import matplotlib
matplotlib.use("Agg")
import matplotlib.patches as mpatches
from matplotlib.patches import FancyBboxPatch
import matplotlib.pyplot as plt
import numpy as np
from PIL import Image

PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
ARTIFACT_DIR = r"C:\Users\ryzen\.gemini\antigravity\brain\e2411bdc-9ae6-43b1-bd76-6473cc3fa5db"
DOCS_FIG_DIR = os.path.join(PROJECT_ROOT, "docs", "manual_figures")
SCREENSHOT_PATH = os.path.join(
    ARTIFACT_DIR, ".user_uploaded", "media_1797186362080_9bfb7144.jpg"
)

# Paleta Magic Walls Ink Azul
MW_CHROME = "#0a0c12"
MW_BG = "#0e1118"
MW_CARD = "#131720"
MW_RAISED = "#1b212e"
MW_GRID = "#232836"
MW_TXT1 = "#eef0f5"
MW_TXT2 = "#a3a9b8"
MW_TXT3 = "#848da2"
MW_BLUE = "#38bdf8"
MW_GREEN = "#4cc38a"
MW_GREEN_BG = "#10231b"
MW_RED = "#e5484d"
MW_RED_BG = "#261316"
MW_GOLD = "#d4a259"
MW_GOLD_BG = "#211d17"
MW_PURPLE = "#a78bfa"

plt.rcParams["font.family"] = "DejaVu Sans"
plt.rcParams["font.weight"] = "normal"
plt.rcParams["text.parse_math"] = False


def _save_both(fig, filename: str) -> str:
    os.makedirs(ARTIFACT_DIR, exist_ok=True)
    os.makedirs(DOCS_FIG_DIR, exist_ok=True)
    p1 = os.path.join(ARTIFACT_DIR, filename)
    p2 = os.path.join(DOCS_FIG_DIR, filename)
    fig.savefig(p1, dpi=170, facecolor=MW_BG, bbox_inches="tight", pad_inches=0.22)
    shutil.copy2(p1, p2)
    plt.close(fig)
    return p1


def _box(ax, x, y, w, h, *, fc=MW_CARD, ec=MW_GRID, lw=1.2, radius=0.014, alpha=1.0, zorder=2):
    patch = FancyBboxPatch(
        (x, y),
        w,
        h,
        boxstyle=f"round,pad=0,rounding_size={radius}",
        facecolor=fc,
        edgecolor=ec,
        linewidth=lw,
        alpha=alpha,
        zorder=zorder,
    )
    ax.add_patch(patch)
    return patch


def _pill(ax, x, y, w, h, text, *, fc=MW_RAISED, ec=MW_GRID, tc=MW_TXT1, fs=8.8, zorder=4):
    _box(ax, x, y, w, h, fc=fc, ec=ec, lw=1.0, radius=min(w, h) * 0.25, zorder=zorder)
    ax.text(x + w / 2, y + h / 2, text, color=tc, fontsize=fs, fontweight="medium", ha="center", va="center", zorder=zorder + 1)


# ─────────────────────────────────────────────────────────────────────────────
# FIGURA 1 — Raio-X Anotado da Tela Real (walls.css-pro.com.br)
# ─────────────────────────────────────────────────────────────────────────────
def build_fig1_raiox():
    im = Image.open(SCREENSHOT_PATH).convert("RGB")
    w_im, h_im = im.size
    # Recorta barras do sistema/navegador (y=112..962)
    crop_box = (0, 112, w_im, 962)
    im_crop = im.crop(crop_box)
    cw, ch = im_crop.size

    fig = plt.figure(figsize=(14.0, 10.6), facecolor=MW_BG)
    ax = fig.add_axes([0.02, 0.02, 0.96, 0.91])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_facecolor(MW_BG)
    ax.axis("off")

    fig.text(
        0.025,
        0.955,
        "FIGURA 1 · Raio-X Anotado do Painel Ao Vivo (walls.css-pro.com.br)",
        color=MW_TXT1,
        fontsize=14,
        fontweight="semibold",
    )
    fig.text(
        0.025,
        0.930,
        "Guia visual de leitura de cima para baixo: do contexto diário de opções BOVA11 até o gatilho 4/4 e zonas no gráfico M5",
        color=MW_TXT2,
        fontsize=9.8,
    )

    # Coloca imagem real à esquerda
    img_ax = fig.add_axes([0.025, 0.035, 0.34, 0.87])
    img_ax.imshow(im_crop)
    img_ax.set_xlim(0, cw)
    img_ax.set_ylim(ch, 0)
    img_ax.axis("off")

    # Caixas anotadas diretamente sobre a imagem (coordenadas em px da imagem recortada 472x850)
    zones = [
        {
            "num": "1",
            "title": "Barra Superior de Navegação",
            "px": (4, 4, cw - 8, 56),
            "color": MW_BLUE,
            "body": (
                "• Aba Walls (WIN/WDO) vs Radar Opções (Ações B3)\n"
                "• Visão Dupla / WIN / WDO + seleção de pregão (Hoje ou Replay)"
            ),
        },
        {
            "num": "2",
            "title": "Contexto Opções BOVA11 · WIN (KEEP_BASE)",
            "px": (4, 62, cw - 8, 56),
            "color": MW_GREEN,
            "body": (
                "• Range Implícito (±1,38% / ~2.285 pts) calibra expectativa de alvo\n"
                "• VRP <= 0 (tendência ativa) e alerta âmbar se Skew >= P75 (serrado)"
            ),
        },
        {
            "num": "3",
            "title": "Confluência ao Vivo · WIN × WDO (Motor 4/4)",
            "px": (4, 124, cw - 8, 160),
            "color": MW_PURPLE,
            "body": (
                "• Fluxo 80% Wyckoff + 20% Delta confirmado no fechamento M5\n"
                "• Exige 4/4: Wall/Div + Par Oposto (30m) + Absorção + Espaço VWAP\n"
                "• Entrega ENTRADA, STOP (1 ATR), ALVO WALL e REF 1.5R"
            ),
        },
        {
            "num": "4",
            "title": "Cabeçalho do Ativo + Placar EOD (20 Toques)",
            "px": (4, 292, cw - 8, 152),
            "color": MW_GOLD,
            "body": (
                "• Preço atual, VWAP e níveis GEX (Sup/Res, FlipWall, Call/PutWall)\n"
                "• Placar EOD mede quanto as Walls seguraram nos últimos 20 toques\n"
                "• Regime de Vol + tamanho da Caixinha (±350 pts) e extensão W2"
            ),
        },
        {
            "num": "5",
            "title": "Gráfico M5 + Zonas Estendidas + Fluxo Smart Money",
            "px": (4, 452, cw - 8, 310),
            "color": MW_RED,
            "body": (
                "• Faixa vermelha (topo) e verde (fundo): Zonas W2→MidWall de defesa\n"
                "• Números 1, 2, 3 no preço batem com #1, #2, #3 na onda inferior\n"
                "• Histograma à direita (Vol. Profile) mostra faixas de equilíbrio"
            ),
        },
    ]

    # Coordenadas x no canvas principal correspondentes ao lado direito da imagem (aprox 0.375)
    img_right_x = 0.368
    card_x = 0.425
    card_w = 0.555
    card_ys = [0.79, 0.62, 0.43, 0.23, 0.03]
    card_hs = [0.135, 0.140, 0.165, 0.175, 0.175]

    for idx, z in enumerate(zones):
        col = z["color"]
        x0, y0, w0, h0 = z["px"]
        rect = mpatches.Rectangle((x0, y0), w0, h0, fill=False, edgecolor=col, linewidth=2.0)
        img_ax.add_patch(rect)
        # Badge numérico no canto superior direito da zona (sem cobrir títulos à esquerda)
        badge_x = x0 + w0 - 28
        badge_bg = FancyBboxPatch(
            (badge_x, y0 + 4), 24, 22, boxstyle="round,pad=0,rounding_size=4", facecolor=col, edgecolor=MW_CHROME, linewidth=1.0
        )
        img_ax.add_patch(badge_bg)
        img_ax.text(badge_x + 12, y0 + 15, z["num"], color="#070a10", fontsize=9.5, fontweight="semibold", ha="center", va="center")

        # Calcula posição vertical aproximada do centro da zona na tela inteira para desenhar seta
        # img_ax ocupa y de 0.035 até 0.905 no fig; ax ocupa 0.02 até 0.93
        fig_y_mid = 0.035 + 0.87 * (1.0 - (y0 + h0 * 0.5) / ch)
        ax_y_mid = (fig_y_mid - 0.02) / 0.91

        cy = card_ys[idx]
        ch_card = card_hs[idx]
        _box(ax, card_x, cy, card_w, ch_card, fc=MW_CARD, ec=MW_GRID, lw=1.1, radius=0.012)
        # Trilho esquerdo 2px semântico
        _box(ax, card_x, cy + 0.008, 0.005, ch_card - 0.016, fc=col, ec=col, lw=0, radius=0.002, zorder=3)
        # Badge no card
        _pill(ax, card_x + 0.016, cy + ch_card - 0.042, 0.032, 0.030, z["num"], fc=col, ec=col, tc="#070a10", fs=10)
        ax.text(
            card_x + 0.058,
            cy + ch_card - 0.027,
            z["title"],
            color=MW_TXT1,
            fontsize=11.0,
            fontweight="semibold",
            va="center",
        )
        ax.text(
            card_x + 0.018,
            cy + ch_card - 0.058,
            z["body"],
            color=MW_TXT2,
            fontsize=9.3,
            va="top",
            linespacing=1.42,
        )

        # Seta conectando borda da imagem ao card
        ax.annotate(
            "",
            xy=(card_x - 0.004, cy + ch_card * 0.5),
            xytext=(img_right_x - 0.002, ax_y_mid),
            arrowprops=dict(arrowstyle="->", color=col, lw=1.6, connectionstyle="arc3,rad=0.04"),
            zorder=5,
        )

    return _save_both(fig, "manual_fig1_raiox_painel.png")


# ─────────────────────────────────────────────────────────────────────────────
# FIGURA 2 — Termômetro BOVA11 e Regimes de Alvo no WIN
# ─────────────────────────────────────────────────────────────────────────────
def build_fig2_termometro():
    fig = plt.figure(figsize=(13.5, 7.8), facecolor=MW_BG)
    ax = fig.add_axes([0.02, 0.02, 0.96, 0.94])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_facecolor(MW_BG)
    ax.axis("off")

    ax.text(0.01, 0.96, "FIGURA 2 · Como Ler o Termômetro de Opções BOVA11 · WIN (Passo 1 — 09:00)", color=MW_TXT1, fontsize=13.5, fontweight="semibold")
    ax.text(0.01, 0.92, "Comprovado em 230 sessões WIN/2026 (r = +0,281, p = 0,0000): o termômetro não bloqueia o robô (KEEP_BASE), apenas calibra o tamanho do alvo.", color=MW_TXT2, fontsize=9.8)

    cols = [
        {
            "x": 0.01,
            "col": MW_GREEN,
            "bg": MW_GREEN_BG,
            "badge": "AMPLITUDE ALTA",
            "rule": "Range Implícito >= 1,25%\nou IV Rank 60d >= 66%",
            "hist": "Histórico 2026 (Tercil Alto):\n• Range médio WIN: 2,09%\n• Perna limpa: 88,2%\n• Trend Day Forte: 35,5%",
            "act": "AÇÃO NOS ALVOS WIN:\nEsticar realização até\nWall W2 / MidWall ou W3",
        },
        {
            "x": 0.345,
            "col": MW_BLUE,
            "bg": MW_RAISED,
            "badge": "AMPLITUDE NORMAL",
            "rule": "Range entre 1,00% e 1,24%\ne IV Rank entre 34% e 65%",
            "hist": "Histórico 2026 (Tercil Médio):\n• Range médio WIN: 1,67%–1,75%\n• Perna limpa: 79,4%\n• Fluxo equilibrado",
            "act": "AÇÃO NOS ALVOS WIN:\nOperar alvos estruturais\npadrão do card (W1 / W2)",
        },
        {
            "x": 0.68,
            "col": MW_GOLD,
            "bg": MW_GOLD_BG,
            "badge": "VOL COMPRIMIDA",
            "rule": "Range Implícito < 1,00%\nou IV Rank 60d <= 33%",
            "hist": "Histórico 2026 (Tercil Baixo):\n• Range médio WIN: 1,65%–1,68%\n• Perna limpa: 72,1%\n• Maior chance de retorno ao meio",
            "act": "AÇÃO NOS ALVOS WIN:\nPreferir saídas curtas na\nWall W1 / MidWall",
        },
    ]

    for c in cols:
        x0 = c["x"]
        _box(ax, x0, 0.34, 0.31, 0.53, fc=MW_CARD, ec=c["col"], lw=1.3, radius=0.014)
        _pill(ax, x0 + 0.018, 0.79, 0.274, 0.052, c["badge"], fc=c["bg"], ec=c["col"], tc=c["col"], fs=10.2)
        ax.text(x0 + 0.155, 0.725, c["rule"], color=MW_TXT1, fontsize=9.8, fontweight="medium", ha="center", va="center", linespacing=1.35)
        _box(ax, x0 + 0.018, 0.495, 0.274, 0.17, fc=MW_CHROME, ec=MW_GRID, lw=0.9, radius=0.010)
        ax.text(x0 + 0.030, 0.648, c["hist"], color=MW_TXT2, fontsize=9.0, va="top", linespacing=1.42)
        _box(ax, x0 + 0.018, 0.362, 0.274, 0.112, fc=c["bg"], ec=c["col"], lw=1.0, radius=0.010)
        ax.text(x0 + 0.155, 0.418, c["act"], color=c["col"], fontsize=9.4, fontweight="semibold", ha="center", va="center", linespacing=1.32)

    # Faixa inferior: VRP & Skew 60d
    _box(ax, 0.01, 0.04, 0.48, 0.24, fc=MW_CARD, ec=MW_GREEN, lw=1.1, radius=0.012)
    _pill(ax, 0.028, 0.215, 0.23, 0.042, "VRP = IV_ATM - RV20", fc=MW_GREEN_BG, ec=MW_GREEN, tc=MW_GREEN, fs=9.2)
    ax.text(
        0.028,
        0.195,
        "• VRP <= 0 (Tendência ativa): volatilidade realizada (RV20) superou a IV.\n"
        "  No OOS de 2026 foi o melhor regime do painel WIN (PF 2,58 vs 1,28 em VRP > 0).\n"
        "• VRP > 0 (Opções c/ prêmio): movimento tende a encontrar mais atrito.",
        color=MW_TXT2,
        fontsize=9.1,
        va="top",
        linespacing=1.45,
    )

    _box(ax, 0.51, 0.04, 0.48, 0.24, fc=MW_CARD, ec=MW_GOLD, lw=1.1, radius=0.012)
    _pill(ax, 0.528, 0.215, 0.25, 0.042, "Skew 5% (Put 95% - Call 105%)", fc=MW_GOLD_BG, ec=MW_GOLD, tc=MW_GOLD, fs=9.2)
    ax.text(
        0.528,
        0.195,
        "• Abaixo de P75: proteção normal, leitura limpa nos dois lados.\n"
        "• Skew >= P75 (Alerta âmbar): institucional pagando caro por proteção;\n"
        "  no OOS de 2026 trouxe pregão travado/serrado (PF 1,02 compra · 0,92 venda).",
        color=MW_TXT2,
        fontsize=9.1,
        va="top",
        linespacing=1.45,
    )

    return _save_both(fig, "manual_fig2_termometro_bova11.png")


# ─────────────────────────────────────────────────────────────────────────────
# FIGURA 3 — Anatomia de um Sinal 4/4 (M5 Preço + Fluxo Smart Money + Gestão)
# ─────────────────────────────────────────────────────────────────────────────
def build_fig3_sinal_4de4():
    fig = plt.figure(figsize=(13.5, 8.2), facecolor=MW_BG)
    fig.text(0.025, 0.952, "FIGURA 3 · Anatomia de um Sinal 4/4 Perfeito no WIN (Exemplo de Compra na Zona Verde)", color=MW_TXT1, fontsize=13.5, fontweight="semibold")
    fig.text(0.025, 0.922, "O sinal só confirma após o fechamento do candle M5 dentro da janela operacional (09:05–16:45 BRT), sem repaint.", color=MW_TXT2, fontsize=9.6)

    # Subplot preço M5 (esquerda superior)
    ax_p = fig.add_axes([0.055, 0.34, 0.54, 0.54], facecolor=MW_CARD)
    # Subplot fluxo smart money (esquerda inferior)
    ax_f = fig.add_axes([0.055, 0.08, 0.54, 0.21], facecolor=MW_CARD, sharex=ax_p)

    for a in (ax_p, ax_f):
        a.tick_params(colors=MW_TXT2, labelsize=8.5)
        for sp in a.spines.values():
            sp.set_color(MW_GRID)
            sp.set_linewidth(0.9)
        a.grid(True, color=MW_GRID, linestyle="-", linewidth=0.55, alpha=0.7)

    # Candles sintéticos didáticos M5
    # Queda até Zona Verde, teste fundo #1, repique curto, novo fundo #2 com rejeição + alta até MidWall
    o = [166350, 166220, 166080, 165900, 165700, 165560, 165420, 165340, 165460, 165380, 165310, 165450, 165620, 165810, 165980, 166120]
    c = [166230, 166070, 165890, 165690, 165550, 165410, 165330, 165470, 165390, 165300, 165460, 165630, 165820, 165990, 166140, 166240]
    h = [166400, 166260, 166120, 165930, 165740, 165600, 165450, 165510, 165500, 165410, 165490, 165660, 165850, 166040, 166180, 166290]
    l = [166180, 166010, 165840, 165650, 165500, 165340, 165260, 165300, 165330, 165230, 165255, 165420, 165580, 165770, 165950, 166090]
    xs = np.arange(len(o))

    # Zona estendida compra
    ax_p.axhspan(165200, 165520, color=MW_GREEN, alpha=0.14)
    ax_p.text(
        0.1,
        165490,
        "ZONA ESTENDIDA COMPRA · W2 -> MidWall",
        color=MW_GREEN,
        fontsize=8.3,
        fontweight="semibold",
        bbox=dict(boxstyle="round,pad=0.2", facecolor=MW_CARD, edgecolor="none", alpha=0.88),
        zorder=8,
    )

    # Linhas estruturais e de gestão
    ax_p.axhline(166450, color=MW_GOLD, linestyle="--", linewidth=1.2)
    ax_p.text(0.3, 166470, "VWAP (>= 0,8 ATR de espaço)", color=MW_GOLD, fontsize=8.5)

    ax_p.axhline(166240, color=MW_GREEN, linestyle="-.", linewidth=1.4)
    ax_p.text(11.3, 166265, "ALVO WALL / MidWall", color=MW_GREEN, fontsize=8.8, fontweight="semibold")

    ax_p.axhline(165460, color=MW_BLUE, linestyle=":", linewidth=1.3)
    ax_p.text(11.3, 165480, "ENTRADA (Fech. M5)", color=MW_BLUE, fontsize=8.5)

    ax_p.axhline(165275, color=MW_TXT1, linestyle="-", linewidth=1.1, alpha=0.75)
    ax_p.text(0.3, 165292, "Sup Wall / W2 (165.275)", color=MW_TXT1, fontsize=8.3)

    ax_p.axhline(165090, color=MW_RED, linestyle="--", linewidth=1.3)
    ax_p.text(11.3, 165030, "STOP (1.0 ATR)", color=MW_RED, fontsize=8.5, fontweight="semibold")

    for i in xs:
        col = MW_GREEN if c[i] >= o[i] else MW_RED
        ax_p.plot([i, i], [l[i], h[i]], color=col, linewidth=1.2, zorder=3)
        body_lo = min(o[i], c[i])
        body_h = max(abs(c[i] - o[i]), 18)
        rect = mpatches.Rectangle((i - 0.28, body_lo), 0.56, body_h, facecolor=col, edgecolor=col, zorder=4)
        ax_p.add_patch(rect)

    # Sinal 1 (primeiro toque) e Sinal 2 (divergência 4/4)
    ax_p.scatter([6], [165200], color=MW_TXT3, s=160, zorder=6)
    ax_p.text(6, 165200, "1", color="#070a10", fontsize=8.5, fontweight="semibold", ha="center", va="center", zorder=7)
    ax_p.scatter([10], [165180], color=MW_GREEN, s=220, zorder=6)
    ax_p.text(10, 165180, "2", color="#070a10", fontsize=9.5, fontweight="semibold", ha="center", va="center", zorder=7)
    ax_p.annotate("Gatilho 4/4\n(Barra #10 fecha)", xy=(10.2, 165460), xytext=(7.2, 165880),
                  color=MW_BLUE, fontsize=8.6, fontweight="semibold",
                  arrowprops=dict(arrowstyle="->", color=MW_BLUE, lw=1.4))

    ax_p.set_ylim(164960, 166620)
    ax_p.set_ylabel("Preço WIN (M5)", color=MW_TXT2, fontsize=9)
    plt.setp(ax_p.get_xticklabels(), visible=False)

    # Onda Fluxo Smart Money 80/20 (fundo mais alto em #2 = divergência altista)
    flow = [12, 4, -8, -22, -38, -52, -66, -42, -50, -45, -34, -18, 4, 24, 38, 48]
    ax_f.plot(xs, flow, color=MW_BLUE, linewidth=2.0)
    ax_f.axhline(0, color=MW_TXT3, linewidth=0.8, alpha=0.6)
    ax_f.scatter([6, 10], [flow[6], flow[10]], color=[MW_TXT3, MW_GREEN], s=140, zorder=5)
    ax_f.text(6, flow[6] + 10, "#1", color=MW_TXT2, fontsize=8.5, ha="center")
    ax_f.text(
        10.2,
        flow[10] - 24,
        "#2 (Fundo mais alto!)",
        color=MW_GREEN,
        fontsize=8.5,
        fontweight="semibold",
        ha="center",
        bbox=dict(boxstyle="round,pad=0.18", facecolor=MW_CARD, edgecolor="none", alpha=0.88),
        zorder=8,
    )
    ax_f.plot([6, 10], [flow[6], flow[10]], color=MW_GREEN, linestyle="--", linewidth=1.4)
    ax_f.set_ylim(-85, 65)
    ax_f.set_ylabel("Fluxo 80/20", color=MW_TXT2, fontsize=9)
    ax_f.set_xlabel("Barras M5 (tempo)", color=MW_TXT2, fontsize=9)
    ax_f.set_xticks([0, 3, 6, 10, 13, 15])
    ax_f.set_xticklabels(["10:15", "10:30", "10:45", "11:05", "11:20", "11:30"])

    # Coluna direita: Checklist 4/4 + Regras
    ax_r = fig.add_axes([0.625, 0.08, 0.35, 0.80], facecolor=MW_BG)
    ax_r.set_xlim(0, 1)
    ax_r.set_ylim(0, 1)
    ax_r.axis("off")

    _box(ax_r, 0.0, 0.0, 1.0, 1.0, fc=MW_CARD, ec=MW_PURPLE, lw=1.3, radius=0.02)
    ax_r.text(0.06, 0.94, "CHECKLIST DA ENTRADA 4/4", color=MW_TXT1, fontsize=11.5, fontweight="semibold")
    ax_r.text(0.06, 0.895, "Todas as 4 caixas precisam estar marcadas:", color=MW_TXT3, fontsize=9.0)

    items = [
        ("1. Gatilho Wall/Div", "Preço tocou Wall/Zona e Fluxo\n80/20 formou divergência (#2 > #1).", MW_GREEN),
        ("2. Par Oposto (30m)", "WDO (ou WIN) rejeitou sua Wall\noposta nos últimos 30 minutos.", MW_GREEN),
        ("3. Absorção (Delta)", "Delta confirma defesa real\ncontra a agressão anterior.", MW_GREEN),
        ("4. Espaço VWAP >= 0,8 ATR", "Existe espaço livre suficiente\naté a VWAP sem bater de cara.", MW_GREEN),
    ]
    y_cur = 0.72
    for title, desc, col in items:
        _box(ax_r, 0.05, y_cur, 0.90, 0.135, fc=MW_CHROME, ec=MW_GRID, lw=0.9, radius=0.014)
        _pill(ax_r, 0.075, y_cur + 0.082, 0.075, 0.036, "OK", fc=MW_GREEN_BG, ec=col, tc=col, fs=8.2)
        ax_r.text(0.17, y_cur + 0.100, title, color=MW_TXT1, fontsize=9.8, fontweight="semibold", va="center")
        ax_r.text(0.075, y_cur + 0.064, desc, color=MW_TXT2, fontsize=8.6, va="top", linespacing=1.32)
        y_cur -= 0.155

    _box(ax_r, 0.05, 0.045, 0.90, 0.175, fc=MW_RAISED, ec=MW_BLUE, lw=1.1, radius=0.014)
    ax_r.text(
        0.085,
        0.195,
        "COMO EXECUTAR NO PAINEL:\n"
        "• Nunca antecipe no meio do candle M5.\n"
        "• Entrou 4/4: coloque OCO com STOP (1 ATR)\n"
        "  e ALVO WALL (ajuste W1 vs W2 pelo BOVA11).",
        color=MW_TXT1,
        fontsize=8.8,
        va="top",
        linespacing=1.42,
    )

    return _save_both(fig, "manual_fig3_anatomia_sinal_4de4.png")


# ─────────────────────────────────────────────────────────────────────────────
# FIGURA 4 — Fluxo Passo a Passo da Aba Radar Opções + Teto 6
# ─────────────────────────────────────────────────────────────────────────────
def build_fig4_radar_opcoes():
    fig = plt.figure(figsize=(13.5, 8.2), facecolor=MW_BG)
    ax = fig.add_axes([0.02, 0.02, 0.96, 0.94])
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    ax.set_facecolor(MW_BG)
    ax.axis("off")

    ax.text(0.01, 0.96, "FIGURA 4 · Passo a Passo da Aba Radar Opções (Ações B3 · Teto 6)", color=MW_TXT1, fontsize=13.5, fontweight="semibold")
    ax.text(0.01, 0.922, "Fluxo operacional validado em 4 anos (2023–2026) · 8,5 trades/mês · Reduz risco de pico em 64,7% mantendo Sharpe 2,07.", color=MW_TXT2, fontsize=9.6)

    steps = [
        ("PASSO 1", "Scanner Multi-Venc.", "Painel varre 5, 15 e 35 du\nnos 10 ativos líquidos e\nlista em 'Oportunidades Hoje'.", MW_BLUE),
        ("PASSO 2", "Prioridade & Teto 6", "Ordem: ITM 15du > Straddle\n> Bear Put 5du > ATM 5du.\nNunca passar 6 ops / 2 por ativo.", MW_GREEN),
        ("PASSO 3", "Lote & Copiar Ordem", "Painel calcula lote múltiplo\nde 100 para 5% da banca.\nClique 'Copiar' e envie no broker.", MW_PURPLE),
        ("PASSO 4", "Saída Mecânica", "Apregoar TP +50% logo após\nmontar. Zerar no SL -50% (ATM)\nou prazo D-1 / 5 du (Straddle).", MW_GOLD),
    ]

    xs = [0.01, 0.26, 0.51, 0.76]
    for i, (tag, title, body, col) in enumerate(steps):
        x0 = xs[i]
        _box(ax, x0, 0.61, 0.225, 0.26, fc=MW_CARD, ec=col, lw=1.2, radius=0.014)
        _pill(ax, x0 + 0.015, 0.805, 0.09, 0.042, tag, fc=MW_RAISED, ec=col, tc=col, fs=8.8)
        ax.text(x0 + 0.015, 0.762, title, color=MW_TXT1, fontsize=10.5, fontweight="semibold", va="center")
        ax.text(x0 + 0.015, 0.725, body, color=MW_TXT2, fontsize=8.9, va="top", linespacing=1.42)
        if i < 3:
            ax.annotate("", xy=(xs[i + 1] - 0.005, 0.74), xytext=(x0 + 0.230, 0.74),
                        arrowprops=dict(arrowstyle="->", color=MW_TXT2, lw=1.6))

    # Bloco inferior esquerdo: Visualização do Teto 6 (Slots)
    _box(ax, 0.01, 0.05, 0.48, 0.50, fc=MW_CARD, ec=MW_GRID, lw=1.1, radius=0.014)
    ax.text(0.03, 0.505, "REGRA DO TETO 6 (MÁX. 6 SLOTS · MÁX. 2 POR ATIVO)", color=MW_TXT1, fontsize=10.5, fontweight="semibold")
    ax.text(0.03, 0.468, "Exemplo prático com Banca de R$ 20.000 (Risco 5% = R$ 1.000 / slot):", color=MW_TXT3, fontsize=8.8)

    slots = [
        ("SLOT 1 · PETR4", "Trava Alta ITM 15du · R$ 1.000", True, MW_GREEN),
        ("SLOT 2 · ITUB4", "Long Straddle 35du · R$ 1.000", True, MW_BLUE),
        ("SLOT 3 · VALE3", "Trava Baixa ITM 5du · R$ 1.000", True, MW_RED),
        ("SLOT 4 · PETR4", "Trava Alta ATM 5du · R$ 1.000\n(2/2 em PETR4 atingido!)", True, MW_GOLD),
        ("SLOT 5 · LIVRE", "Disponível para novo gatilho", False, MW_TXT3),
        ("SLOT 6 · LIVRE", "Disponível (risco total máx. 30%)", False, MW_TXT3),
    ]
    for s_idx, (st_lbl, st_txt, occ, scol) in enumerate(slots):
        col_i = s_idx % 2
        row_i = s_idx // 2
        sx = 0.03 + col_i * 0.225
        sy = 0.34 - row_i * 0.118
        _box(ax, sx, sy, 0.21, 0.098, fc=MW_CHROME if not occ else MW_RAISED, ec=scol, lw=1.1, radius=0.010)
        ax.text(sx + 0.012, sy + 0.074, st_lbl, color=scol if occ else MW_TXT3, fontsize=8.8, fontweight="semibold", va="center")
        ax.text(sx + 0.012, sy + 0.048, st_txt, color=MW_TXT2 if occ else MW_TXT3, fontsize=8.0, va="top", linespacing=1.25)

    # Bloco inferior direito: Tabela de Banca + 4 Leis de Ouro
    _box(ax, 0.51, 0.05, 0.48, 0.50, fc=MW_CARD, ec=MW_GRID, lw=1.1, radius=0.014)
    ax.text(0.53, 0.505, "DIMENSIONAMENTO POR BANCA & REGRAS DE OURO", color=MW_TXT1, fontsize=10.5, fontweight="semibold")

    # Mini tabela de banca
    _box(ax, 0.53, 0.295, 0.44, 0.175, fc=MW_CHROME, ec=MW_GRID, lw=0.9, radius=0.010)
    tbl_txt = (
        "Banca        Risco/Op (5%)     Teto 6 (30%)      Média Hist. Líq.\n"
        "R$ 10.000    R$ 500            R$ 3.000          ~R$ 740 – 835 / mês\n"
        "R$ 15.000    R$ 750            R$ 4.500          ~R$ 1.050 – 1.250 / mês\n"
        "R$ 20.000+   R$ 1.000 (comp.)  R$ 6.000          CAGR 72,6% (teto 2,5k)"
    )
    ax.text(0.545, 0.452, tbl_txt, color=MW_TXT2, fontsize=8.5, family="monospace", va="top", linespacing=1.55)

    _box(ax, 0.53, 0.072, 0.44, 0.20, fc=MW_RAISED, ec=MW_GREEN, lw=1.0, radius=0.010)
    laws_txt = (
        "REGRAS INEGOCIÁVEIS (PROVADAS EM 23.620 TRADES):\n"
        "1. Priorize ações >= R$ 25 (PETR4, VALE3, ITUB4, BBAS3, BOVA11).\n"
        "2. Zero travas a crédito (PF líquido < 0,87 na B3).\n"
        "3. Nunca opere BOVA11 na Trava Alta ATM 5du (bloqueado no painel).\n"
        "4. Se spread do book > 4%, apregoe no mid (não agrida a mercado)."
    )
    ax.text(0.545, 0.254, laws_txt, color=MW_TXT1, fontsize=8.6, va="top", linespacing=1.42)

    return _save_both(fig, "manual_fig4_fluxo_radar_opcoes.png")


# ─────────────────────────────────────────────────────────────────────────────
# FIGURA 5 — Mapa Visual de Payoff dos 4 Setups Validados (2x2)
# ─────────────────────────────────────────────────────────────────────────────
def build_fig5_payoffs():
    fig, axes = plt.subplots(2, 2, figsize=(13.5, 9.0), facecolor=MW_BG)
    fig.subplots_adjust(left=0.06, right=0.97, top=0.82, bottom=0.07, hspace=0.40, wspace=0.18)

    fig.text(0.03, 0.955, "FIGURA 5 · Desenho de Payoff e Regras dos 4 Setups Validados (Walk-Forward 2023–2026)", color=MW_TXT1, fontsize=13.5, fontweight="semibold")
    fig.text(0.03, 0.925, "Todos possuem risco máximo travado no débito pago na entrada · Saída ativa (TP +50% ou tempo) evita a semana do vencimento.", color=MW_TXT2, fontsize=9.6)

    setups = [
        {
            "title": "1. Trava Alta ITM 15du (PRIO #1 · WR 74,5%)",
            "sub": "Compra Call -3% / Venda Call +1% · Gatilho: 12–18 du, VRP >= +3, IVR >= 50%",
            "stats": "OOS PF 2,44 · Saída: TP +50% máx. ou D-1",
            "spot": 40.0,
            "kind": "bull_itm",
            "color": MW_GREEN,
        },
        {
            "title": "2. Trava Alta ATM 5du (PRIO #4 · Payoff 1,80x)",
            "sub": "Compra Call ATM / Venda +4% · Gatilho: 3–7 du, >= R$ 25, sem BOVA11, IV baixa",
            "stats": "OOS PF 1,76 · Saída: TP +50% / Stop -50% / D-1",
            "spot": 40.0,
            "kind": "bull_atm",
            "color": MW_BLUE,
        },
        {
            "title": "3. Trava Baixa ITM 5du (PRIO #3 · WR 62,1%)",
            "sub": "Compra Put +3% / Venda Put -1% · Gatilho: 3–7 du, >= R$ 25, R/R >= 0,85x",
            "stats": "OOS PF 1,72 · Saída: TP +50% máx. ou D-1",
            "spot": 40.0,
            "kind": "bear_itm",
            "color": MW_RED,
        },
        {
            "title": "4. Long Straddle 35du (PRIO #2 · OOS PF 2,64)",
            "sub": "Compra Call ATM + Put ATM · Gatilho: 28–46 du, >= R$ 25, EMA20/50 + Vol alta",
            "stats": "Stress PF 1,73 · Saída: TP +50% déb. ou 5 du rest.",
            "spot": 40.0,
            "kind": "straddle",
            "color": MW_GOLD,
        },
    ]

    for ax, sd in zip(axes.flat, setups):
        ax.set_facecolor(MW_CARD)
        ax.tick_params(colors=MW_TXT2, labelsize=8.5)
        for sp in ax.spines.values():
            sp.set_color(MW_GRID)
            sp.set_linewidth(0.9)
        ax.grid(True, color=MW_GRID, linestyle="-", linewidth=0.55, alpha=0.7)

        s = sd["spot"]
        px = np.linspace(35.0, 45.0, 220)
        kind = sd["kind"]
        if kind == "bull_itm":
            k1, k2, deb = 38.8, 40.4, 0.90
            pnl = np.maximum(0.0, px - k1) - np.maximum(0.0, px - k2) - deb
            tp_lvl = 0.5 * ((k2 - k1) - deb)
            be = [k1 + deb]
        elif kind == "bull_atm":
            k1, k2, deb = 40.0, 41.6, 0.55
            pnl = np.maximum(0.0, px - k1) - np.maximum(0.0, px - k2) - deb
            tp_lvl = 0.5 * ((k2 - k1) - deb)
            be = [k1 + deb]
        elif kind == "bear_itm":
            k1, k2, deb = 41.2, 39.6, 0.82
            pnl = np.maximum(0.0, k1 - px) - np.maximum(0.0, k2 - px) - deb
            tp_lvl = 0.5 * ((k1 - k2) - deb)
            be = [k1 - deb]
        else:
            k1, deb = 40.0, 2.80
            pnl = np.maximum(0.0, px - k1) + np.maximum(0.0, k1 - px) - deb
            tp_lvl = 0.5 * deb
            be = [k1 - deb, k1 + deb]

        ax.axhline(0, color=MW_TXT3, linewidth=0.9, alpha=0.6)
        ax.axvline(s, color=MW_BLUE, linestyle=":", linewidth=1.1, label="Spot atual")
        ax.axhline(tp_lvl, color=MW_GREEN, linestyle="--", linewidth=1.2)
        tp_x = 40.0 if kind == "straddle" else 35.2
        tp_ha = "center" if kind == "straddle" else "left"
        ax.text(
            tp_x,
            tp_lvl + 0.08,
            f"Alvo TP +50% (+R$ {tp_lvl:.2f})",
            color=MW_GREEN,
            fontsize=8.2,
            fontweight="semibold",
            ha=tp_ha,
            bbox=dict(boxstyle="round,pad=0.15", facecolor=MW_CARD, edgecolor="none", alpha=0.85),
        )

        ax.fill_between(px, pnl, 0, where=(pnl >= 0), color=MW_GREEN, alpha=0.16, interpolate=True)
        ax.fill_between(px, pnl, 0, where=(pnl < 0), color=MW_RED, alpha=0.16, interpolate=True)
        ax.plot(px, pnl, color=sd["color"], linewidth=2.1)

        for b in be:
            ax.scatter([b], [0], color=MW_TXT1, s=26, zorder=5)
            ax.text(b, -0.22, f"BE {b:.2f}", color=MW_TXT1, fontsize=7.8, ha="center")

        y_min = min(float(pnl.min()), -deb) - 0.55
        y_max = max(float(pnl.max()), tp_lvl) + 0.65
        ax.set_ylim(y_min, y_max)
        ax.set_title(f"{sd['title']}\n{sd['sub']}", color=MW_TXT1, fontsize=9.8, loc="left", pad=8)
        ax.text(
            0.02,
            0.05,
            f"Risco Máx.: -R$ {deb:.2f}/op | {sd['stats']}",
            transform=ax.transAxes,
            color=MW_TXT2,
            fontsize=8.2,
            bbox=dict(boxstyle="round,pad=0.3", facecolor=MW_CHROME, edgecolor=MW_GRID, lw=0.8),
        )
        ax.set_ylabel("PnL / opção (R$)", color=MW_TXT2, fontsize=8.5)
        ax.set_xlabel("Preço da Ação no Vencimento (Spot ref. R$ 40,00)", color=MW_TXT2, fontsize=8.5)

    return _save_both(fig, "manual_fig5_payoff_4_setups.png")


def main():
    f1 = build_fig1_raiox()
    f2 = build_fig2_termometro()
    f3 = build_fig3_sinal_4de4()
    f4 = build_fig4_radar_opcoes()
    f5 = build_fig5_payoffs()
    print("Generated 5 figures cleanly:")
    for p in (f1, f2, f3, f4, f5):
        print(" ", p)


if __name__ == "__main__":
    main()
