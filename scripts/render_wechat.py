from __future__ import annotations
import argparse, html, re
from pathlib import Path
try:
    from .common import html_to_text
except ImportError:
    from common import html_to_text

STYLE = {
    "body": "font-family:Arial,'Microsoft YaHei',sans-serif;color:#242424;font-size:16px;line-height:1.85;letter-spacing:.2px;word-break:break-word;",
    "p": "margin:0 0 18px 0;line-height:1.85;",
    "h2": "font-size:20px;line-height:1.5;font-weight:700;color:#202020;margin:30px 0 14px 0;padding-left:10px;border-left:3px solid #218c72;",
    "h3": "font-size:17px;line-height:1.5;font-weight:700;color:#333;margin:22px 0 10px 0;",
    "blockquote": "margin:16px 0;padding:10px 14px;border-left:3px solid #9aa8a2;background:#f6f8f7;color:#555;",
    "img": "max-width:100%;height:auto;display:block;margin:18px auto;",
    "li": "margin:0 0 8px 0;",
    "table": "width:100%;border-collapse:collapse;margin:18px 0;font-size:14px;",
    "math_block": "margin:20px 0;padding:16px 20px;background:#f6f8f7;border-radius:8px;border:1px solid #e2eae5;text-align:center;box-shadow:0 1px 2px rgba(0,0,0,0.02);",
    "math_font": "font-family:Cambria,'Times New Roman',Georgia,serif;font-size:18px;color:#1c2e2a;letter-spacing:.3px;line-height:1.6;",
    "inline_math": "font-family:Cambria,'Times New Roman',Georgia,serif;font-size:1.05em;color:#1c2e2a;padding:0 2px;",
}

def format_math_latex(tex: str) -> str:
    s = tex.strip()
    # 1. Escape HTML special characters
    s = s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

    # 2. Fractions: \frac{a}{b} -> HTML fraction
    def replace_frac(m):
        num, den = m.group(1), m.group(2)
        return (
            f'<span style="display:inline-block;vertical-align:middle;text-align:center;margin:0 4px;">'
            f'<span style="display:block;border-bottom:1.5px solid #1c2e2a;padding:0 3px;line-height:1.1;font-size:0.85em;">{num}</span>'
            f'<span style="display:block;padding:0 3px;line-height:1.1;font-size:0.85em;">{den}</span>'
            f'</span>'
        )
    s = re.sub(r'\\frac\{([^}]+)\}\{([^}]+)\}', replace_frac, s)

    # 3. Greek and math symbols
    symbols = {
        r'\Delta': 'Δ', r'\pi': 'π', r'\gamma': '<i>γ</i>', r'\mu': 'μ',
        r'\alpha': '<i>α</i>', r'\beta': '<i>β</i>', r'\theta': '<i>θ</i>', r'\sigma': '<i>σ</i>',
        r'\lambda': '<i>λ</i>', r'\omega': '<i>ω</i>', r'\times': '×', r'\pm': '±',
        r'\le': '≤', r'\ge': '≥', r'\ne': '≠', r'\approx': '≈',
        r'\infty': '∞', r'\cdot': '·', r'\partial': '∂'
    }
    for k, v in symbols.items():
        s = s.replace(k, v)

    # 4. Superscripts and subscripts
    s = re.sub(r'\^\{([^}]+)\}', r'<sup>\1</sup>', s)
    s = re.sub(r'\^([0-9a-zA-Z*+-]+)', r'<sup>\1</sup>', s)
    s = re.sub(r'_\{([^}]+)\}', r'<sub>\1</sub>', s)
    s = re.sub(r'_([0-9a-zA-Z*+-]+)', r'<sub>\1</sub>', s)

    # 5. Italicize standalone single variables G, r, g, q (not inside existing tags)
    s = re.sub(r'(?<![<a-zA-Z/])([Grgq])(?![a-zA-Z>])', r'<i>\1</i>', s)
    s = re.sub(r'Δ\s+', 'Δ', s)
    s = re.sub(r'(?<=[ =,(])-(?=\d|\w|<)', '−', s)
    return s

def inline(text: str) -> str:
    # 1. Protect inline math before markdown italics/bold
    math_tokens = []
    def save_math(m):
        tex = m.group(1)
        formatted = format_math_latex(tex)
        math_tokens.append(f'<span style="{STYLE["inline_math"]}">{formatted}</span>')
        return f"__MATH_TOKEN_{len(math_tokens)-1}__"

    text_sub = re.sub(r'\$([^$]+)\$', save_math, text)

    s = html.escape(text_sub, quote=False)
    s = re.sub(r'`([^`]+)`', r'<code style="background:#f3f4f4;padding:2px 4px;border-radius:3px;">\1</code>', s)
    s = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', s)
    s = re.sub(r'(?<!\*)\*([^*]+)\*(?!\*)', r'<em>\1</em>', s)
    s = re.sub(r'\[([^\]]+)\]\((https?://[^\s)]+)\)', r'<a href="\2" style="color:#1677a8;text-decoration:none;">\1</a>', s)
    s = re.sub(r'!\[([^\]]*)\]\(([^)]+)\)', lambda m: '<img alt="' + m.group(1) + '" src="" data-local-path="' + html.escape(m.group(2), quote=True) + '" style="' + STYLE['img'] + '"/>', s)

    # Restore math tokens
    for idx, token in enumerate(math_tokens):
        s = s.replace(f"__MATH_TOKEN_{idx}__", token)
    return s

def render(md: str) -> str:
    lines = md.splitlines()
    out = []
    i = 0
    first_h1 = True
    while i < len(lines):
        line = lines[i].strip()
        if not line or line.startswith('<!--'):
            i += 1
            continue
        if line.startswith('---') and i == 0:
            i += 1
            while i < len(lines) and not lines[i].strip().startswith('---'):
                i += 1
            i += 1
            continue
        if line.startswith('$$'):
            buf = [line.lstrip('$').rstrip('$')]
            if not line.endswith('$$') or line == '$$':
                i += 1
                while i < len(lines) and not lines[i].strip().endswith('$$'):
                    buf.append(lines[i].strip())
                    i += 1
                if i < len(lines):
                    buf.append(lines[i].strip().rstrip('$'))
            formula_tex = " ".join(b for b in buf if b).strip()
            formatted = format_math_latex(formula_tex)
            out.append(f'<section style="{STYLE["math_block"]}"><div style="{STYLE["math_font"]}">{formatted}</div></section>')
            i += 1
            continue
        if line.startswith('# '):
            if first_h1:
                first_h1 = False
            else:
                out.append(f'<h2 style="{STYLE["h2"]}">{inline(line[2:].strip())}</h2>')
            i += 1
            continue
        if line.startswith('## '):
            out.append(f'<h2 style="{STYLE["h2"]}">{inline(line[3:])}</h2>')
            i += 1
            continue
        if line.startswith('### '):
            out.append(f'<h3 style="{STYLE["h3"]}">{inline(line[4:])}</h3>')
            i += 1
            continue
        if line.startswith('> '):
            buf = []
            while i < len(lines) and lines[i].strip().startswith('> '):
                buf.append(lines[i].strip()[2:])
                i += 1
            out.append(f'<blockquote style="{STYLE["blockquote"]}"><p style="{STYLE["p"]}">{inline(" ".join(buf))}</p></blockquote>')
            continue
        if line.startswith('|'):
            rows = []
            while i < len(lines) and lines[i].strip().startswith('|'):
                cells = [c.strip() for c in lines[i].strip().strip('|').split('|')]
                if not all(re.fullmatch(r'[-: ]+', c or ' ') for c in cells):
                    rows.append(cells)
                i += 1
            if rows:
                table = ['<table style="' + STYLE['table'] + '">']
                for ri, row in enumerate(rows):
                    tag = 'th' if ri == 0 else 'td'
                    table.append('<tr>')
                    for cell in row:
                        table.append(f'<{tag} style="border:1px solid #d9dfdc;padding:7px 8px;text-align:left;">{inline(cell)}</{tag}>')
                    table.append('</tr>')
                table.append('</table>')
                out.append(''.join(table))
            continue
        if re.match(r'^[-*+] ', line) or re.match(r'^\d+[.)] ', line):
            ordered = bool(re.match(r'^\d+[.)] ', line))
            tag = 'ol' if ordered else 'ul'
            items = []
            while i < len(lines) and (re.match(r'^\s*[-*+] ', lines[i]) or re.match(r'^\s*\d+[.)] ', lines[i])):
                val = re.sub(r'^\s*(?:[-*+] |\d+[.)] )', '', lines[i].strip())
                items.append(f'<li style="{STYLE["li"]}">{inline(val)}</li>')
                i += 1
            out.append(f'<{tag} style="padding-left:24px;margin:0 0 18px 0;">' + ''.join(items) + f'</{tag}>')
            continue
        buf = [line]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r'^(#{1,3} |>|\| |[-*+] |\d+[.)] |\$\$)', lines[i].strip()):
            buf.append(lines[i].strip())
            i += 1
        out.append(f'<p style="{STYLE["p"]}">{inline(" ".join(buf))}</p>')
    return '<section style="' + STYLE['body'] + 'max-width:720px;margin:0 auto;padding:12px 16px;">' + ''.join(out) + '</section>'

def main() -> int:
    p = argparse.ArgumentParser(description="Render Markdown to WeChat-safe HTML with inline styles")
    p.add_argument("article")
    p.add_argument("--output")
    a = p.parse_args()
    src = Path(a.article).resolve()
    body = render(src.read_text(encoding="utf-8"))
    dest = Path(a.output).resolve() if a.output else src.with_suffix(".html")
    dest.write_text('<!doctype html><html><head><meta charset="utf-8"></head><body>' + body + '</body></html>', encoding="utf-8")
    print(f"Rendered: {dest} ({len(body.encode('utf-8'))} body bytes; {len(html_to_text(body))} text chars)")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
