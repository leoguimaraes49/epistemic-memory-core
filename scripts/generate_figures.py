#!/usr/bin/env python3
"""Draws the figures of the README and the architecture page. The first one is checked against a real run of the engine.

    python scripts/generate_figures.py            # writes docs/figures/*.svg
    python scripts/generate_figures.py --check    # fails if the files are out of date

Drawn as marks on paper: black for what was written, blue pencil for what is current,
red pencil for what was withdrawn. SVG by hand, standard library only.
"""
from __future__ import annotations

import argparse
import sys
import tempfile
from html import escape
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT), str(ROOT / "examples")]
OUT = ROOT / "docs" / "figures"

THEMES = {
    "light": {"paper": "#ffffff", "ink": "#1f2328", "soft": "#59636e", "rule": "#9aa4af", "red": "#c62828", "blue": "#1f5fbf"},
    "dark": {"paper": "#0d1117", "ink": "#e6edf3", "soft": "#9198a1", "rule": "#59636e", "red": "#ff7b72", "blue": "#79b8ff"},
}
SERIF = "'Iowan Old Style','Palatino Linotype',Palatino,'Book Antiqua',Georgia,serif"
SANS = "-apple-system,BlinkMacSystemFont,'Segoe UI','Noto Sans',Helvetica,Arial,sans-serif"

TEXT = {
    "en": {
        "sheets": [("Vendor quote", ["GPU cluster, first year:"]),
                   ("Cluster fits the budget", ["The cost is under the", "240,000 USD cap."]),
                   ("Approve the vendor", ["The cost is within", "the budget."])],
        "old": "225,000 USD", "new": "261,000 USD",
        "notes": ["revised by the vendor", "withdrawn: cites the old quote", "withdrawn: rests on the one before"],
        "cites": "cites", "search": "What the agent finds when it searches",
        "before": "Before", "after": "After",
        "alt": "A vendor quote is corrected from 225,000 to 261,000 USD. The two conclusions that depended on it are "
               "crossed out, and a search now returns only the quote.",
        "write": "Writing", "read": "Reading",
        "w": [("Agent", "MCP, Python or HTTP"), ("Checks", "schema, sources cited, who said it"), ("SQLite", "the change is proposed"),
              ("Markdown note", "locked, written, synced"), ("SQLite", "the change is confirmed")],
        "r": [("Agent", "gets results with sources"), ("Search", "text, links, local vectors"), ("Validity", "cites a current revision?"),
              ("Integrity", "file matches its hash?"), ("Markdown notes", "and SQLite")],
        "alt2": "Writing goes from the agent through checks, a proposal in SQLite, a locked Markdown file and a confirmation "
                "in SQLite. Reading verifies file hashes and cited revisions before search returns anything.",
        "parts": ["Who uses it", "Comes in through", "Engine", "On your disk"],
        "users": [("Your Python agent", "SDK"), ("Claude or any MCP client", "MCP server"),
                  ("A program in any language", "HTTP gateway"), ("You", "Terminal, web pages")],
        "engine": [("Checks", "who said it, what it cites"), ("Knowledge", "links and validity"),
                   ("Search", "text, links, vectors"), ("Verifier", "sums, fields, chains")],
        "disk": [("Markdown notes", "the content"), ("SQLite ledger", "what was confirmed"), ("Search index", "can be rebuilt")],
        "alt3": "Python agents, MCP clients, other programs and people reach the same engine through the SDK, the MCP server, "
                "the HTTP gateway or the command line. The engine checks, links, searches and verifies, and keeps Markdown "
                "notes, a SQLite ledger and a search index on the local disk.",
    },
    "pt": {
        "sheets": [("Cotação do fornecedor", ["Cluster, primeiro ano:"]),
                   ("O cluster cabe no orçamento", ["O custo está abaixo do", "teto de 240.000 dólares."]),
                   ("Aprovar o fornecedor", ["O custo está dentro", "do orçamento."])],
        "old": "225.000 dólares", "new": "261.000 dólares",
        "notes": ["corrigida pelo fornecedor", "retirada: cita a cotação antiga", "retirada: apoiada na anterior"],
        "cites": "cita", "search": "O que o agente encontra quando busca",
        "before": "Antes", "after": "Depois",
        "alt": "Uma cotação é corrigida de 225.000 para 261.000 dólares. As duas conclusões que dependiam dela aparecem "
               "riscadas, e a busca passa a devolver só a cotação.",
        "write": "Gravação", "read": "Leitura",
        "w": [("Agente", "MCP, Python ou HTTP"), ("Verificações", "formato, fontes, quem disse"), ("SQLite", "a mudança é proposta"),
              ("Nota Markdown", "travada, escrita, sincronizada"), ("SQLite", "a mudança é confirmada")],
        "r": [("Agente", "recebe com as fontes"), ("Busca", "texto, ligações, vetores"), ("Validade", "cita revisão atual?"),
              ("Integridade", "arquivo confere com o hash?"), ("Notas Markdown", "e SQLite")],
        "alt2": "A gravação vai do agente às verificações, a uma proposta no SQLite, a um arquivo Markdown travado e à confirmação "
                "no SQLite. A leitura confere hashes e revisões citadas antes de a busca devolver algo.",
        "parts": ["Quem usa", "Entra por", "Motor", "No seu disco"],
        "users": [("Seu agente em Python", "SDK"), ("Claude ou cliente MCP", "Servidor MCP"),
                  ("Outras linguagens", "Gateway HTTP"), ("Você", "Terminal, páginas web")],
        "engine": [("Verificações", "quem disse, o que cita"), ("Conhecimento", "ligações e validade"),
                   ("Busca", "texto, ligações, vetores"), ("Verificador", "somas, campos, cadeias")],
        "disk": [("Notas Markdown", "o conteúdo"), ("Registro SQLite", "o que foi confirmado"), ("Índice de busca", "pode ser refeito")],
        "alt3": "Agentes em Python, clientes MCP, outros programas e pessoas chegam ao mesmo motor pelo SDK, pelo servidor MCP, "
                "pelo gateway HTTP ou pelo terminal. O motor verifica, liga, busca e confere, e guarda notas Markdown, um "
                "registro SQLite e um índice de busca no disco local.",
    },
}


def text(x, y, value, fill, size=16, family=SANS, anchor="start", weight=400, length=None):
    fixed = f' textLength="{length}" lengthAdjust="spacingAndGlyphs"' if length else ""
    return (f'<text x="{x}" y="{y}" fill="{fill}" font-family="{family}" font-size="{size}" '
            f'font-weight="{weight}" text-anchor="{anchor}"{fixed}>{escape(value)}</text>')


def pencil(ends, color, width=2.6):
    """A stroke with the slight wander of a hand."""
    (x, y), (nx, ny) = ends
    third, rise = (nx - x) / 3, (ny - y) / 3
    path = f"M{x} {y}C{x + third:.0f} {y + rise - 7:.0f} {nx - third:.0f} {ny - rise + 7:.0f} {nx} {ny}"
    return f'<path d="{path}" fill="none" stroke="{color}" stroke-width="{width}" stroke-linecap="round" stroke-linejoin="round"/>'


def arrow(x1, y, x2, color):
    way = 1 if x2 > x1 else -1
    return (f'<path d="M{x1} {y}H{x2}M{x2 - 7 * way} {y - 5}L{x2} {y}L{x2 - 7 * way} {y + 5}" fill="none" '
            f'stroke="{color}" stroke-width="1.4"/>')


def svg(width, height, label, body):
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {width} {height}" width="{width}" height="{height}" '
            f'role="img" aria-label="{escape(label, quote=True)}">\n' + "\n".join(body) + "\n</svg>\n")


def cascade(lang, theme):
    t, c = TEXT[lang], THEMES[theme]
    width, sheet, gap, top, tall = 860, 244, 64, 14, 150
    out = []
    for i, (title, lines) in enumerate(t["sheets"]):
        x = i * (sheet + gap)
        out.append(f'<rect x="{x + 1}" y="{top}" width="{sheet - 2}" height="{tall}" fill="{c["paper"]}" stroke="{c["rule"]}" stroke-width="1.4"/>')
        out.append(text(x + 16, top + 31, title, c["ink"], 17, SERIF, weight=700))
        for n, line in enumerate(lines):
            out.append(text(x + 16, top + 61 + 23 * n, line, c["ink"], 16, SERIF))
        if i == 0:
            span = 112 if lang == "en" else 124
            out.append(text(x + 16, top + 88, t["old"], c["soft"], 16, SERIF, length=span))
            out.append(pencil([(x + 10, top + 86), (x + 24 + span, top + 81)], c["red"]))
            out.append(text(x + 16, top + 118, t["new"], c["blue"], 18, SERIF, weight=700, length=span + 14))
        else:
            out.append(pencil([(x + 16, top + tall - 16), (x + sheet - 18, top + 48)], c["red"], 3))
            out.append(arrow(x - 6, top + 75, x - gap + 6, c["soft"]))
            out.append(text(x - gap / 2, top + 65, t["cites"], c["soft"], 13.5, anchor="middle"))
        out.append(text(x + 1, top + tall + 24, t["notes"][i], c["blue"] if i == 0 else c["red"], 14.5))
    y = top + tall + 66
    out.append(text(1, y, t["search"], c["ink"], 16, weight=600))
    names = [s[0] for s in t["sheets"]]
    for row, (label, found) in enumerate(((t["before"], names), (t["after"], names[:1]))):
        yy = y + 32 + row * 32
        out.append(f'<path d="M1 {yy - 21}H{width - 1}" stroke="{c["rule"]}" stroke-width="1"/>')
        out.append(text(1, yy, label, c["soft"], 15))
        for i, name in enumerate(found):
            out.append(text(90 + i * 256, yy, name, c["ink"], 16, SERIF))
    return svg(width, y + 78, t["alt"], out)


def paths(lang, theme):
    t, c = TEXT[lang], THEMES[theme]
    width, column = 860, 172
    out = []
    for row, (label, steps, forward) in enumerate(((t["write"], t["w"], True), (t["read"], t["r"], False))):
        y = 24 + row * 124
        out.append(text(1, y, label, c["ink"], 16, weight=600))
        out.append(f'<path d="M1 {y + 12}H{width - 1}" stroke="{c["rule"]}" stroke-width="1"/>')
        for i, (name, detail) in enumerate(steps):
            x = 1 + i * column
            out.append(text(x, y + 44, name, c["ink"], 17, SERIF, weight=700))
            words, lines = detail.split(), [""]
            for w in words:
                if len(lines[-1]) + len(w) > 19:
                    lines.append("")
                lines[-1] = (lines[-1] + " " + w).strip()
            for n, line in enumerate(lines):
                out.append(text(x, y + 65 + 17 * n, line, c["soft"], 13.5))
            if i:
                a, b = (x - 34, x - 10) if forward else (x - 10, x - 34)
                out.append(arrow(a, y + 39, b, c["blue"]))
    return svg(width, 238, t["alt2"], out)


def parts(lang, theme):
    t, c = TEXT[lang], THEMES[theme]
    width, top, row = 860, 44, 52
    tall = row * 4
    left, box, right = (1, 236), (452, 210), 716
    out = [text(x, 18, name, c["soft"], 14.5) for x, name in zip((left[0], left[1], box[0], right), t["parts"])]
    for i, (user, door) in enumerate(t["users"]):
        y = top + i * row
        out.append(f'<path d="M1 {y - 14}H{box[0] - 52}" stroke="{c["rule"]}" stroke-width="1"/>')
        out.append(text(left[0], y + 17, user, c["ink"], 15.5))
        out.append(text(left[1], y + 17, door, c["ink"], 16, SERIF, weight=700))
        out.append(arrow(box[0] - 34, y + 12, box[0] - 8, c["blue"]))
    out.append(f'<rect x="{box[0]}" y="{top - 14}" width="{box[1]}" height="{tall}" fill="{c["paper"]}" stroke="{c["ink"]}" stroke-width="1.6"/>')
    for i, (name, detail) in enumerate(t["engine"]):
        y = top + i * row
        out.append(text(box[0] + 18, y + 10, name, c["ink"], 17, SERIF, weight=700))
        out.append(text(box[0] + 18, y + 28, detail, c["soft"], 13.5))
    for i, (name, detail) in enumerate(t["disk"]):
        y = top + 14 + i * 66
        out.append(arrow(right - 50, y + 5, right - 12, c["blue"]))
        out.append(text(right, y + 10, name, c["ink"], 16, SERIF, weight=700))
        out.append(text(right, y + 28, detail, c["soft"], 13.5))
    return svg(width, top + tall, t["alt3"], out)


def check_against_engine():
    """The figure may only show what the engine does."""
    import quickstart
    with tempfile.TemporaryDirectory(dir=ROOT / "testes_temporarios", prefix="figures-", ignore_cleanup_errors=True) as folder:
        real = quickstart.run(folder)
    names = [s[0] for s in TEXT["en"]["sheets"]]
    if set(real["before"]) != set(names) or real["after"] != names[:1]:
        raise SystemExit(f"the engine no longer does what the figure shows: {real['before']} -> {real['after']}")


def main() -> int:
    ap = argparse.ArgumentParser(description="Draw the README figures")
    ap.add_argument("--check", action="store_true")
    args = ap.parse_args()
    (ROOT / "testes_temporarios").mkdir(exist_ok=True)
    check_against_engine()
    files = {f"{name}-{lang}-{theme}.svg": draw(lang, theme)
             for name, draw in (("cascade", cascade), ("paths", paths), ("parts", parts)) for lang in TEXT for theme in THEMES}
    OUT.mkdir(parents=True, exist_ok=True)
    if args.check:
        old = [n for n, body in files.items() if not (OUT / n).is_file() or (OUT / n).read_text(encoding="utf-8") != body]
        print("out of date: " + ", ".join(old) if old else "figures are up to date")
        return 1 if old else 0
    for name, body in files.items():
        (OUT / name).write_text(body, encoding="utf-8", newline="\n")
        print("docs/figures/" + name)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
