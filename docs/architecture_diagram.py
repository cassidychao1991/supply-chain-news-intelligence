"""Draw the web pipeline's architecture as built (2026-11-20).

Usage: python docs/architecture_diagram.py [out.png]   (default: docs/architecture.png; needs matplotlib)
"""
import sys
from pathlib import Path

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt                                       # noqa: E402
from matplotlib.patches import FancyArrowPatch, FancyBboxPatch        # noqa: E402

OUT = Path(sys.argv[1]) if len(sys.argv) > 1 else Path(__file__).resolve().parent / "architecture.png"
W, H = 1800, 1120
NAVY, BLUE, TEAL, GOLD, GREEN = "#17324D", "#2C5F9E", "#0090B5", "#C4922E", "#2E7D5B"
LIGHT, GREY, LINE, INK = "#E4EEF7", "#5B6B7B", "#CBD5E1", "#1F2937"
fig = plt.figure(figsize=(W / 100, H / 100), dpi=100)
ax = fig.add_axes([0, 0, 1, 1]); ax.set_xlim(0, W); ax.set_ylim(H, 0); ax.axis("off")


def box(x, y, w, h, fc, ec="none", r=10, lw=1.5, ls="-"):
    ax.add_patch(FancyBboxPatch((x, y), w, h, boxstyle=f"round,pad=0,rounding_size={r}", fc=fc, ec=ec, lw=lw, ls=ls))


def text(x, y, s, size, color=NAVY, weight="normal", ha="left", va="center"):
    ax.text(x, y, s, fontsize=size, color=color, fontweight=weight, ha=ha, va=va)


text(W / 2, 50, "WEB PIPELINE ARCHITECTURE", 30, BLUE, "bold", ha="center")
box(760, 84, 280, 10, TEAL, r=5)
text(W / 2, 114, "As built, 20 November 2026  ·  Data Contract v1.4  ·  one always-on computer; the scheduler calls "
                 "run.py due every 30 minutes (Pacific time)", 12, GREY, ha="center")

box(70, 140, 1662, 70, "#F3F6FA", LINE, r=12)
text(100, 175, "INPUTS", 19, TEAL, "bold")
text(215, 175, "Source Master (16 public news sites)   |   Keyword Master   |   "
               "OpenAI API (gpt-5.6-luna, the operator's own key)   |   pipeline/config.toml", 14.5, INK)

TOP, BOTTOM, CARD_H, STEP = 234, 780, 96, 107
cols = [
    (70, 400, "1 DAILY COLLECTION", "EVERY DAY 06:00 · NO LLM", TEAL, [
        ("1", "Discovery", "News entry pages, RSS/Atom, sitemaps; only\npages not seen before (seen-URL registry)", False),
        ("1A", "Access + date filter", "Public pages only, no paywall bypass;\npublished the run day or the day before", False),
        ("1B", "Scope screen", "Keyword Master rules, no LLM; unrelated\npages stop here", False),
        ("1C", "Save + duplicate check", "Cleaned text kept; repeats of the last 7 days\nremoved; article registry", False)]),
    (506, 400, "2 WEEKLY PACKAGE", "MONDAY 07:00 · NO LLM", BLUE, [
        ("2", "Select the week", "Articles of Monday to Sunday, plus late ones\nup to 7 days older", False),
        ("2A", "Lineage check (H1)", "Broken records removed (no source, no text,\nrepeat); the week goes on", False),
        ("2B", "Chunking", "Articles cut into parts; an article over 20\nparts is skipped (cost guard)", False),
        ("2C", "Package checks", "Volume, silent or blocked sources, dates:\nrecorded as warnings, never a stop", False)]),
    (943, 400, "3 EXTRACTION + STEP 4", "RIGHT AFTER · PAID", GOLD, [
        ("3", "LLM extraction", "Facts with their evidence quote: price, lead\ntime, availability, capacity, lifecycle (03B-v7)", True),
        ("4", "Normalize + map", "Keyword Master mapping, rules 4.x,\nquote checked against the page", False),
        ("5", "Events + actions", "Facts merged into events; action rules of\ncontract 5.3; weekly category signal", False),
        ("6", "Event texts", "Event summary and action reason\nwritten from the facts", True)]),
    (1380, 352, "4 CHECK + DELIVER", "ABOUT 08:00", GREEN, [
        ("7", "Checks", "Level 1 value checks and\nPower BI file check", False),
        ("8", "Weekly Power BI file", "Step4_Review_<Monday>.xlsx; fixed\nsheets and columns (contract 7.1)", False),
        ("9", "Copy to Power BI folder", "OneDrive or any folder Power BI\nreads; never overwrites", False),
        ("10", "Power BI report", "Refreshes on its own schedule\n(Power BI deliverable)", False)]),
]
for x, w, title, pill, pc, cards in cols:
    box(x, TOP, w, BOTTOM - TOP, "white", LINE, r=14)
    text(x + 17, TOP + 29, title, 16, NAVY, "bold")
    box(x + 16, TOP + 54, 276, 32, pc, r=16)
    text(x + 29, TOP + 70, pill, 10.5, "white", "bold")
    for i, (num, name, sub, llm) in enumerate(cards):
        cy = TOP + 100 + i * STEP
        box(x + 16, cy, w - 33, CARD_H, TEAL if llm else LIGHT, r=10)
        fg, sg = ("white", "white") if llm else (NAVY, GREY)
        text(x + 31, cy + 23, num, 15, fg, "bold")
        text(x + 72, cy + 22, name, 13.5, fg, "bold" if llm else "normal")
        text(x + 72, cy + 42, sub, 9.5, sg, va="top")
ARROW_Y = TOP + 100 + STEP + CARD_H / 2
for x in (472, 909, 1346):
    ax.add_patch(FancyArrowPatch((x, ARROW_Y), (x + 32, ARROW_Y), arrowstyle="-|>", mutation_scale=18, color=TEAL, lw=2.5))

EM = BOTTOM + 26
box(70, EM, 1662, 104, "#FFF7EB", GOLD, r=12)
text(100, EM + 32, "EMAIL", 18, GOLD, "bold")
text(100, EM + 64, "optional", 10, "#7A5A1E")
text(300, EM + 32, "Weekly summary, once the file is built:  ready - no action needed  |  ready - N items to check  |  "
                   "NOT delivered - action needed", 13.5, "#7A5A1E", "bold")
text(300, EM + 70, "Alerts only when the week is held: package not built by 14:00 Monday  ·  extraction or Step 4 "
                   "failed  ·  no daily run for 2 days", 13.5, "#7A5A1E")

Y = EM + 146
text(70, Y, "Cross-cutting:", 14.5, NAVY, "bold")
text(232, Y, "run_id + manifest on every run  |  registries of pages and articles seen  |  DONE / FAILED markers "
             "(a failed paid step is never retried by itself)  |  tokens logged per run", 13, INK)
box(70, Y + 34, 36, 36, TEAL, r=2); text(118, Y + 52, "OpenAI model (3, 6)", 14, INK)
box(430, Y + 34, 36, 36, LIGHT, r=2); text(478, Y + 52, "Python rules: collection, packaging, mapping, events, checks", 14, INK)
text(70, Y + 104, "As built 2026-11-20. Web pipeline only: the Power BI report and the other pipelines of the project are not shown.",
     9.5, GREY)
fig.savefig(OUT, dpi=100, facecolor="white")
print(OUT)
