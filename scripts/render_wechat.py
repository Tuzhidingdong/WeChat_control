from __future__ import annotations
import argparse, html, re
from pathlib import Path

STYLE = {
    "body": "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,'Helvetica Neue',Arial,'PingFang SC','Hiragino Sans GB','Microsoft YaHei',sans-serif;color:#242424;font-size:16px;line-height:1.85;letter-spacing:.2px;word-break:normal;overflow-wrap:break-word;text-align:justify;text-justify:inter-ideograph;line-break:strict;",
    "p": "margin:0 0 18px 0;line-height:1.85;text-align:justify;text-justify:inter-ideograph;",
    "h2": "font-size:20px;line-height:1.5;font-weight:700;color:#202020;margin:30px 0 14px 0;padding-left:10px;border-left:3px solid #218c72;",
    "h3": "font-size:17px;line-height:1.5;font-weight:700;color:#333;margin:22px 0 10px 0;",
    "blockquote": "margin:16px 0;padding:10px 14px;border-left:3px solid #9aa8a2;background:#f6f8f7;color:#555;text-align:justify;text-justify:inter-ideograph;",
    "img": "max-width:100%;height:auto;display:block;margin:18px auto;",
    "li": "margin:0 0 8px 0;text-align:justify;text-justify:inter-ideograph;",
    "table": "width:100%;border-collapse:collapse;margin:18px 0;font-size:14px;",
    "math_block": "margin:20px 0;padding:16px 20px;background:#f6f8f7;border-radius:8px;border:1px solid #e2eae5;text-align:center;box-shadow:0 1px 2px rgba(0,0,0,0.02);",
    "math_font": "font-family:Cambria,'Times New Roman',Georgia,serif;font-size:18px;color:#1c2e2a;letter-spacing:.3px;line-height:1.6;",
    "inline_math": "font-family:Cambria,'Times New Roman',Georgia,serif;font-size:1.05em;color:#1c2e2a;padding:0 2px;",
    "meta_card": "margin:22px 0;padding:14px 18px;background:#f8faf9;border-left:3px solid #218c72;border-radius:4px;font-size:14.5px;line-height:1.75;color:#333;box-shadow:0 1px 2px rgba(0,0,0,0.02);",
    "byline_box": "margin:32px 0 12px 0;padding:12px;background:#f9faf9;border-radius:4px;text-align:center;font-size:14px;color:#666;letter-spacing:1px;border:1px solid #edf2ef;",
    "column_pill": "display:inline-block;background:#e8f4f0;color:#1d7a63;font-size:13px;font-weight:600;padding:4px 12px;border-radius:16px;margin:4px 0 16px 0;letter-spacing:0.5px;",
    "code_pre": "background:#f6f8f7;padding:12px 14px;border-radius:6px;overflow-x:auto;font-family:Consolas,Menlo,Monaco,monospace;font-size:13.5px;line-height:1.55;color:#2c3e50;border:1px solid #e8ece9;margin:18px 0;"
}

def format_math_latex(tex: str) -> str:
    s = tex.strip()
    s = s.replace('&', '&amp;').replace('<', '&lt;').replace('>', '&gt;')

    # 1. Delimiters: clean sizing delimiters \left and \right
    s = re.sub(r'\\left\s*\(', '(', s)
    s = re.sub(r'\\right\s*\)', ')', s)
    s = re.sub(r'\\left\s*\[', '[', s)
    s = re.sub(r'\\right\s*\]', ']', s)
    s = re.sub(r'\\left\s*\\\{', '{', s)
    s = re.sub(r'\\right\s*\\\}', '}', s)
    s = re.sub(r'\\left\s*\|', '|', s)
    s = re.sub(r'\\right\s*\|', '|', s)
    s = re.sub(r'\\left\s*\.', '', s)
    s = re.sub(r'\\right\s*\.', '', s)
    s = re.sub(r'\\left\b', '', s)
    s = re.sub(r'\\right\b', '', s)

    # 2. Text / Roman fonts: \text{...}, \mathrm{...}, \rm{...}
    s = re.sub(r'\\(?:text|mathrm|rm|operatorname)\{([^}]+)\}', r'\1', s)
    s = re.sub(r'\\mathbf\{([^}]+)\}', r'<strong>\1</strong>', s)

    # 3. Operators: \sum, \prod, \int, \min, \max, etc.
    operators = {
        r'\sum': '∑', r'\prod': '∏', r'\coprod': '∐', r'\int': '∫', r'\iint': '∬', r'\iiint': '∭', r'\oint': '∮',
        r'\nabla': '∇', r'\min': 'min', r'\max': 'max', r'\inf': 'inf', r'\sup': 'sup',
        r'\lim': 'lim', r'\ln': 'ln', r'\log': 'log', r'\exp': 'exp',
        r'\sin': 'sin', r'\cos': 'cos', r'\tan': 'tan', r'\cot': 'cot', r'\sec': 'sec', r'\csc': 'csc',
        r'\det': 'det', r'\deg': 'deg'
    }
    for op, repl in operators.items():
        s = re.sub(re.escape(op) + r'(?![a-zA-Z])', repl, s)

    # 4. Fractions: \frac{a}{b} -> robust inline-table
    def replace_frac(m):
        num, den = m.group(1).strip(), m.group(2).strip()
        return (
            f'<table style="display:inline-table;vertical-align:middle;border-collapse:collapse;margin:0 4px;border:none;background:transparent;">'
            f'<tr><td style="border:none;border-bottom:1.5px solid #1c2e2a;padding:1px 4px;text-align:center;font-size:0.88em;line-height:1.15;font-family:inherit;">{num}</td></tr>'
            f'<tr><td style="border:none;padding:1px 4px;text-align:center;font-size:0.88em;line-height:1.15;font-family:inherit;">{den}</td></tr>'
            f'</table>'
        )
    for _ in range(2):
        s = re.sub(r'\\frac\{([^{}]+)\}\{([^{}]+)\}', replace_frac, s)

    # 5. Greek and Math Symbols (sorted by length descending with boundary check)
    symbols = {
        r'\cdots': '⋯', r'\dots': '…', r'\ldots': '…', r'\vdots': '⋮', r'\ddots': '⋱',
        r'\Delta': 'Δ', r'\nabla': '∇', r'\pi': 'π', r'\gamma': '<i>γ</i>', r'\Gamma': 'Γ',
        r'\mu': 'μ', r'\alpha': '<i>α</i>', r'\beta': '<i>β</i>', r'\theta': '<i>θ</i>', r'\Theta': 'Θ',
        r'\sigma': '<i>σ</i>', r'\Sigma': 'Σ', r'\lambda': '<i>λ</i>', r'\Lambda': 'Λ',
        r'\omega': '<i>ω</i>', r'\Omega': 'Ω', r'\phi': '<i>ϕ</i>', r'\Phi': 'Φ',
        r'\psi': '<i>ψ</i>', r'\Psi': 'Ψ', r'\tau': '<i>τ</i>', r'\rho': '<i>ρ</i>',
        r'\kappa': '<i>κ</i>', r'\epsilon': '<i>ε</i>', r'\varepsilon': '<i>ε</i>',
        r'\zeta': '<i>ζ</i>', r'\eta': '<i>η</i>', r'\xi': '<i>ξ</i>', r'\Xi': 'Ξ',
        r'\chi': '<i>χ</i>', r'\nu': '<i>ν</i>',
        r'\times': '×', r'\pm': '±', r'\mp': '∓', r'\cdot': '·', r'\div': '÷',
        r'\approx': '≈', r'\sim': '∼', r'\simeq': '≃', r'\cong': '≅', r'\equiv': '≡',
        r'\ne': '≠', r'\neq': '≠', r'\le': '≤', r'\leq': '≤', r'\ge': '≥', r'\geq': '≥',
        r'\ll': '≪', r'\gg': '≫', r'\infty': '∞', r'\propto': '∝', r'\partial': '∂',
        r'\in': '∈', r'\notin': '∉', r'\subset': '⊂', r'\subseteq': '⊆', r'\cap': '∩', r'\cup': '∪',
        r'\forall': '∀', r'\exists': '∃',
        r'\rightarrow': '→', r'\to': '→', r'\leftarrow': '←',
        r'\Rightarrow': '⇒', r'\Leftarrow': '⇐', r'\Leftrightarrow': '⇔',
        r'\quad': '&nbsp;&nbsp;', r'\qquad': '&nbsp;&nbsp;&nbsp;&nbsp;',
        r'\,': '&nbsp;', r'\;': '&nbsp;&nbsp;', r'\!': ''
    }
    sorted_symbols = sorted(symbols.items(), key=lambda x: len(x[0]), reverse=True)
    for k, v in sorted_symbols:
        pattern = re.escape(k) + r'(?![a-zA-Z])'
        s = re.sub(pattern, v, s)

    # 6. Superscripts and Subscripts
    s = re.sub(r'\^\{([^}]+)\}', r'<sup>\1</sup>', s)
    s = re.sub(r'\^([0-9a-zA-Z*+-]+)', r'<sup>\1</sup>', s)
    s = re.sub(r'_\{([^}]+)\}', r'<sub>\1</sub>', s)
    s = re.sub(r'_([0-9a-zA-Z*+-]+)', r'<sub>\1</sub>', s)

    # 7. Italicize standalone single variables
    s = re.sub(r'(?<![<a-zA-Z/])([Grgq])(?![a-zA-Z>])', r'<i>\1</i>', s)
    s = re.sub(r'Δ\s+', 'Δ', s)
    s = re.sub(r'(?<=[ =,(])-(?=\d|\w|<)', '−', s)
    return s

def inline(text: str) -> str:
    math_tokens = []
    def save_math(m):
        tex = m.group(1)
        formatted = format_math_latex(tex)
        math_tokens.append(f'<span style="{STYLE["inline_math"]}">{formatted}</span>')
        return f"__MATH_TOKEN_{len(math_tokens)-1}__"

    text_sub = re.sub(r'\$([^$]+)\$', save_math, text)

    s = html.escape(text_sub, quote=False)
    s = re.sub(r'`([^`]+)`', r'<code style="background:#f3f4f4;padding:2px 4px;border-radius:3px;font-family:Consolas,monospace;">\1</code>', s)
    s = re.sub(r'\*\*([^*]+?)\*\*[:：]', r'<strong>\1：</strong>', s)
    s = re.sub(r'\*\*(.+?)\*\*', r'<strong>\1</strong>', s)
    s = re.sub(r'(?<!\*)\*([^*]+)\*(?!\*)', r'<em>\1</em>', s)
    s = re.sub(r'\[([^\]]+)\]\((https?://[^\s)]+)\)', r'<a href="\2" style="color:#1677a8;text-decoration:none;">\1</a>', s)
    def render_img_match(m):
        cap = m.group(1).strip()
        u = m.group(2).strip()
        img_src = u if u.startswith(('http://', 'https://', '//')) else ''
        local_attr = f' data-local-path="{html.escape(u, quote=True)}"' if not img_src else ''
        base_style = STYLE["img"]
        img_tag = f'<img alt="{html.escape(cap, quote=True)}" src="{img_src}"{local_attr} style="{base_style}border-radius:6px;box-shadow:0 2px 5px rgba(0,0,0,0.03);"/>'
        if cap:
            return f'<section style="margin:22px 0;text-align:center;">{img_tag}<div style="font-size:13.5px;line-height:1.65;color:#666;margin:8px auto 0 auto;padding:0 8px;text-align:justify;background:#fafbfa;border-radius:4px;padding:6px 12px;border:1px solid #f0f2f0;">{inline(cap)}</div></section>'
        return img_tag

    s = re.sub(r'!\[([^\]]*)\]\(([^)]+)\)', render_img_match, s)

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
            
        # Top-of-file YAML or thematic breaks
        if line.startswith('---'):
            if i == 0:
                i += 1
                while i < len(lines) and not lines[i].strip().startswith('---'):
                    i += 1
                i += 1
                continue
            else:
                out.append('<hr style="border:none;border-top:1px solid #e2eae5;margin:28px 0;"/>')
                i += 1
                continue

        # Column pill tag
        if line.startswith('🏷️') or '专栏：' in line:
            out.append(f'<div style="{STYLE["column_pill"]}">{inline(line)}</div>')
            i += 1
            continue

        # Byline box (撰文 / 审核 / 编辑)
        if (line.startswith('撰文：') or line.startswith('文 /') or line.startswith('整理：') or line.startswith('编译：')) and ('审核' in line or '编辑' in line or '校订' in line):
            out.append(f'<section style="{STYLE["byline_box"]}">{inline(line)}</section>')
            i += 1
            continue

        # Metadata cards: 文献信息：/ 项目信息：/ 文件信息：
        if line.startswith('文献信息：') or line.startswith('项目信息：') or line.startswith('文件信息：'):
            card_lines = [f'<strong>{inline(line)}</strong>']
            i += 1
            while i < len(lines) and lines[i].strip() and not lines[i].strip().startswith('#') and not lines[i].strip().startswith('---') and not (lines[i].strip().startswith('撰文：') or lines[i].strip().startswith('整理：')):
                sub_l = lines[i].strip()
                card_lines.append(f'<div style="margin:4px 0;">{inline(sub_l)}</div>')
                i += 1
            out.append(f'<section style="{STYLE["meta_card"]}">' + ''.join(card_lines) + '</section>')
            continue

        # Code blocks: ``` ... ```
        if line.startswith('```'):
            code_lines = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith('```'):
                code_lines.append(html.escape(lines[i]))
                i += 1
            if i < len(lines):
                i += 1
            code_str = "\n".join(code_lines)
            out.append(f'<pre style="{STYLE["code_pre"]}"><code>{code_str}</code></pre>')
            continue

        # Math block: $$ ... $$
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

        # Headers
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

        # Blockquote
        if line.startswith('> '):
            buf = []
            while i < len(lines) and lines[i].strip().startswith('> '):
                buf.append(lines[i].strip()[2:])
                i += 1
            out.append(f'<blockquote style="{STYLE["blockquote"]}"><p style="{STYLE["p"]}">{inline(" ".join(buf))}</p></blockquote>')
            continue

        # Tables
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

        # Lists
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

        # Image block: ![caption](url)
        if line.startswith('!['):
            m_img = re.match(r'^!\[([^\]]*)\]\(([^)]+)\)', line)
            if m_img:
                cap = m_img.group(1).strip()
                u = m_img.group(2).strip()
                img_src = u if u.startswith(('http://', 'https://', '//')) else ''
                img_p = f'<p style="text-align:center;margin:22px 0 6px 0;"><img data-src="{img_src}" src="{img_src}" style="max-width:100%;height:auto;display:block;margin:0 auto;border-radius:6px;box-shadow:0 2px 6px rgba(0,0,0,0.06);"/></p>'
                if cap:
                    m_title = re.match(r'^(图\s*\d+\s*[｜|]\s*[^。.]+?[。.]\s*)(.*)$', cap, re.DOTALL)
                    if m_title:
                        title_part = m_title.group(1).strip()
                        desc_part = m_title.group(2).strip()
                        cap_inner = (
                            f'<div style="font-size:14px;font-weight:700;color:#1e293b;line-height:1.55;margin-bottom:6px;">{inline(title_part)}</div>'
                            f'<div style="font-size:13px;line-height:1.7;color:#475569;text-align:justify;text-justify:inter-ideograph;">{inline(desc_part)}</div>'
                        )
                    else:
                        cap_inner = f'<div style="font-size:13px;line-height:1.7;color:#475569;text-align:justify;text-justify:inter-ideograph;">{inline(cap)}</div>'
                    cap_p = f'<div style="max-width:100%;margin:0 auto 22px auto;padding:10px 14px;background:#f8fafc;border-radius:6px;border:1px solid #e2e8f0;box-sizing:border-box;">{cap_inner}</div>'
                    out.append(img_p + cap_p)
                else:
                    out.append(img_p)
                i += 1
                continue

        # Paragraph
        buf = [line]
        i += 1
        while i < len(lines) and lines[i].strip() and not re.match(r'^(#{1,3} |>|\| |[-*+] |\d+[.)] |\$\$|```|---|!\[)', lines[i].strip()) and not (lines[i].strip().startswith('文献信息：') or lines[i].strip().startswith('项目信息：') or lines[i].strip().startswith('文件信息：') or lines[i].strip().startswith('🏷️')):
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
    print(f"Rendered: {dest}")
    return 0

if __name__ == "__main__":
    raise SystemExit(main())
