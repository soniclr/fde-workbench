"""Render local Markdown reading copies; PDF/Word export requires a separate request."""
from pathlib import Path
import re
import markdown

ROOT = Path(__file__).resolve().parents[1]
SOURCES = ['README.md', 'CHANGELOG.md', 'AGENTS.md']
SOURCES += [str(p.relative_to(ROOT)) for p in sorted((ROOT / 'docs').rglob('*.md'))]
SOURCES += ['.agents/skills/fde-project-init/SKILL.md', 'legacy/demo/README.md']
for name in SOURCES:
    source = ROOT / name
    text = source.read_text()
    if text.startswith('---\n'):
        text = text.split('\n---\n', 1)[1]
    body = markdown.markdown(text, extensions=['tables', 'fenced_code'])
    body = re.sub(r'href="([^"#]+)\.md(#[^"]*)?"', lambda m: f'href="{m[1]}.html{m[2] or ""}"', body)
    html = '<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1"><style>body{font:16px/1.8 system-ui,sans-serif;max-width:1000px;margin:48px auto;padding:0 24px;color:#20312f}a{color:#087d68}h1,h2,h3{line-height:1.4;margin-top:2em}table{border-collapse:collapse;width:100%}td,th{border:1px solid #d8e0dd;padding:8px;text-align:left}pre{overflow:auto;padding:20px;background:#f3f6f5}code{font-size:.9em}img{max-width:100%}</style><body>' + body + '</body></html>'
    source.with_suffix('.html').write_text(html)
