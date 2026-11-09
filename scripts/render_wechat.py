from __future__ import annotations
import argparse,html,re
from pathlib import Path
try: from .common import html_to_text
except ImportError: from common import html_to_text
STYLE={"body":"font-family:Arial,'Microsoft YaHei',sans-serif;color:#242424;font-size:16px;line-height:1.85;letter-spacing:.2px;word-break:break-word;",
"p":"margin:0 0 18px 0;line-height:1.85;","h2":"font-size:20px;line-height:1.5;font-weight:700;color:#202020;margin:30px 0 14px 0;padding-left:10px;border-left:3px solid #218c72;",
"h3":"font-size:17px;line-height:1.5;font-weight:700;color:#333;margin:22px 0 10px 0;","blockquote":"margin:16px 0;padding:10px 14px;border-left:3px solid #9aa8a2;background:#f6f8f7;color:#555;",
"img":"max-width:100%;height:auto;display:block;margin:18px auto;","li":"margin:0 0 8px 0;","table":"width:100%;border-collapse:collapse;margin:18px 0;font-size:14px;"}
def inline(text:str)->str:
    s=html.escape(text,quote=False)
    s=re.sub(r'`([^`]+)`',r'<code style="background:#f3f4f4;padding:2px 4px;border-radius:3px;">\1</code>',s)
    s=re.sub(r'\*\*(.+?)\*\*',r'<strong>\1</strong>',s)
    s=re.sub(r'(?<!\*)\*([^*]+)\*(?!\*)',r'<em>\1</em>',s)
    s=re.sub(r'\[([^\]]+)\]\((https?://[^\s)]+)\)',r'<a href="\2" style="color:#1677a8;text-decoration:none;">\1</a>',s)
    s=re.sub(r'!\[([^\]]*)\]\(([^)]+)\)',lambda m:'<img alt="'+m.group(1)+'" src="" data-local-path="'+html.escape(m.group(2),quote=True)+'" style="'+STYLE['img']+'"/>',s)
    return s
def render(md:str)->str:
    lines=md.splitlines();out=[];i=0;first_h1=True
    while i<len(lines):
        line=lines[i].strip()
        if not line or line.startswith('<!--'):i+=1;continue
        if line.startswith('---') and i==0:
            i+=1
            while i<len(lines) and not lines[i].strip().startswith('---'):i+=1
            i+=1;continue
        if line.startswith('# '):
            if first_h1:first_h1=False
            else:out.append(f'<h2 style="{STYLE["h2"]}">{inline(line[2:].strip())}</h2>')
            i+=1;continue
        if line.startswith('## '):out.append(f'<h2 style="{STYLE["h2"]}">{inline(line[3:])}</h2>');i+=1;continue
        if line.startswith('### '):out.append(f'<h3 style="{STYLE["h3"]}">{inline(line[4:])}</h3>');i+=1;continue
        if line.startswith('> '):
            buf=[]
            while i<len(lines) and lines[i].strip().startswith('> '):buf.append(lines[i].strip()[2:]);i+=1
            out.append(f'<blockquote style="{STYLE["blockquote"]}"><p style="{STYLE["p"]}">{inline(" ".join(buf))}</p></blockquote>');continue
        if line.startswith('|'):
            rows=[]
            while i<len(lines) and lines[i].strip().startswith('|'):
                cells=[c.strip() for c in lines[i].strip().strip('|').split('|')]
                if not all(re.fullmatch(r'[-: ]+',c or ' ') for c in cells):rows.append(cells)
                i+=1
            if rows:
                table=['<table style="'+STYLE['table']+'">']
                for ri,row in enumerate(rows):
                    tag='th' if ri==0 else 'td';table.append('<tr>')
                    for cell in row:table.append(f'<{tag} style="border:1px solid #d9dfdc;padding:7px 8px;text-align:left;">{inline(cell)}</{tag}>')
                    table.append('</tr>')
                table.append('</table>');out.append(''.join(table))
            continue
        if re.match(r'^[-*+] ',line) or re.match(r'^\d+[.)] ',line):
            ordered=bool(re.match(r'^\d+[.)] ',line));tag='ol' if ordered else 'ul';items=[]
            while i<len(lines) and (re.match(r'^\s*[-*+] ',lines[i]) or re.match(r'^\s*\d+[.)] ',lines[i])):
                val=re.sub(r'^\s*(?:[-*+] |\d+[.)] )','',lines[i].strip());items.append(f'<li style="{STYLE["li"]}">{inline(val)}</li>');i+=1
            out.append(f'<{tag} style="padding-left:24px;margin:0 0 18px 0;">'+''.join(items)+f'</{tag}>');continue
        buf=[line];i+=1
        while i<len(lines) and lines[i].strip() and not re.match(r'^(#{1,3} |>|\| |[-*+] |\d+[.)] )',lines[i].strip()):
            buf.append(lines[i].strip());i+=1
        out.append(f'<p style="{STYLE["p"]}">{inline(" ".join(buf))}</p>')
    return '<section style="'+STYLE['body']+'max-width:720px;margin:0 auto;padding:12px 16px;">'+''.join(out)+'</section>'
def main()->int:
    p=argparse.ArgumentParser(description="Render Markdown to WeChat-safe HTML with inline styles");p.add_argument("article");p.add_argument("--output");a=p.parse_args()
    src=Path(a.article).resolve();body=render(src.read_text(encoding="utf-8"));dest=Path(a.output).resolve() if a.output else src.with_suffix(".html")
    dest.write_text('<!doctype html><html><head><meta charset="utf-8"></head><body>'+body+'</body></html>',encoding="utf-8")
    print(f"Rendered: {dest} ({len(body.encode('utf-8'))} body bytes; {len(html_to_text(body))} text chars)");return 0
if __name__=="__main__":raise SystemExit(main())
