"""Check local links in maintained Markdown sources and HTML reading copies.

Frozen demo project documents are fixtures, so they are intentionally excluded.
Run after render_docs.py; no documents or targets are changed by this command.
"""

from __future__ import annotations

import re
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote, urlsplit

ROOT = Path(__file__).resolve().parents[1]
ENTRYPOINTS = (
    "README",
    "AGENTS",
    "CHANGELOG",
    ".agents/skills/fde-project-init/SKILL",
    "legacy/demo/README",
)


class HtmlLinks(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.links = []

    def handle_starttag(self, tag, attrs):
        for key, value in attrs:
            if key in {"href", "src"} and value:
                self.links.append((self.getpos()[0], value))

    handle_startendtag = handle_starttag


def markdown_links(text):
    """Read inline/reference links, excluding fenced and inline code examples."""
    fence = None
    for number, line in enumerate(text.splitlines(), 1):
        marker = re.match(r"^\s{0,3}(`{3,}|~{3,})", line)
        if marker:
            token = marker[1]
            if fence is None:
                fence = token
            elif token[0] == fence[0] and len(token) >= len(fence):
                fence = None
            continue
        if fence is not None:
            continue
        line = re.sub(r"(`+).*?\1", "", line)
        # Angle-bracket destinations may contain spaces; bare destinations use
        # URL-encoded spaces, as in normal portable Markdown links.
        for match in re.finditer(r"\]\(\s*(?:<([^>\n]+)>|([^\s)]+))", line):
            yield number, match[1] or match[2]
        reference = re.match(r"^\s{0,3}\[[^\]^][^\]]*\]:\s*(?:<([^>\n]+)>|(\S+))", line)
        if reference:
            yield number, reference[1] or reference[2]
        parser = HtmlLinks()
        parser.feed(line)
        for _, target in parser.links:
            yield number, target


def sources():
    selected = {ROOT / (stem + suffix) for stem in ENTRYPOINTS for suffix in (".md", ".html")}
    selected.update(path for path in (ROOT / "docs").rglob("*") if path.suffix in {".md", ".html"})
    return sorted(selected)


def main():
    errors = []
    checked = 0
    documents = sources()
    for source in documents:
        name = source.relative_to(ROOT).as_posix()
        if not source.is_file():
            errors.append(f"{name}: 文件缺失，请先运行 tools/render_docs.py")
            continue
        text = source.read_text(encoding="utf-8")
        if source.suffix == ".html":
            parser = HtmlLinks()
            parser.feed(text)
            links = parser.links
        else:
            links = markdown_links(text)
        for number, target in links:
            target = unescape(target.strip())
            parsed = urlsplit(target)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            path = unquote(parsed.path)
            destination = source.parent / path
            checked += 1
            if not destination.exists():
                errors.append(f"{name}:{number}: {target}")
    if errors:
        print("本地文档引用检查失败：")
        for error in errors:
            print("- " + error)
        raise SystemExit(1)
    print(f"本地文档引用检查通过：{len(documents)} 份文档，{checked} 个本地引用。")


if __name__ == "__main__":
    main()
