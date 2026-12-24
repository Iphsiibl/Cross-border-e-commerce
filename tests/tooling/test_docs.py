"""Keep navigation in the project guide and the generated matrix usable."""

from pathlib import Path
import re
from urllib.parse import unquote, urlsplit


def broken_links(root):
    files = [root / "README.md", root / "AGENTS.md", *(root / "docs").rglob("*.md")]
    broken = []
    for page in files:
        if page.relative_to(root).parts[:3] in {
            ("docs", "requirements", "private"),
            ("docs", "requirements", "sources"),
        }:
            continue
        content = page.read_text(encoding="utf-8")
        for link in re.findall(r"\[[^\]\n]*\]\(([^)\n]+)\)", content):
            url = urlsplit(link)
            if url.scheme or url.netloc or not url.path:
                continue
            target = (page.parent / unquote(url.path)).resolve()
            if not target.is_relative_to(root) or not target.exists():
                broken.append(f"{page.relative_to(root)} -> {link}")
    return broken


def test_relative_document_links():
    assert not broken_links(Path(__file__).resolve().parents[2])


def test_check_project_guides_but_skip_originals(tmp_path):
    for name in ("README.md", "AGENTS.md"):
        (tmp_path / name).touch()
    for name in ("private", "sources", "guide"):
        path = tmp_path / "docs/requirements" / name / "original.md"
        path.parent.mkdir(parents=True)
        path.write_text("[source](external-file.md)", encoding="utf-8")
    broken = broken_links(tmp_path)
    assert len(broken) == 1 and "guide" in broken[0]
