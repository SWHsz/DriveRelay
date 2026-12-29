"""Check paired guides and template references without a network connection."""

import re
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
TEMPLATES = ROOT / "driverelay" / "templates"
GUIDES = [
    ROOT / "README.md",
    ROOT / "reports" / "acceptance.md",
    *sorted(DOCS.glob("*.md")),
]
GUIDES = [p for p in GUIDES if not p.name.endswith((".en.md", ".zh-CN.md"))]


def read(path):
    return path.read_text(encoding="utf-8")


def english(path):
    return path.with_suffix(".en" + path.suffix)


def test_guides_link_both_ways_and_share_commands():
    for path in GUIDES:
        translated = english(path)
        zh, en = read(path), read(translated)
        assert f"[English]({translated.name})" in zh, path
        assert f"[简体中文]({path.name})" in en, translated
        blocks = r"```.*?```"
        assert re.findall(blocks, zh, re.DOTALL) == re.findall(blocks, en, re.DOTALL), (
            path
        )
    assert set(DOCS.glob("*.en.md")) == {
        english(path) for path in GUIDES if path.parent == DOCS
    }


def test_document_links_and_section_targets():
    for path in [*GUIDES, *map(english, GUIDES), DOCS / "license.zh-CN.md"]:
        for link in re.findall(r"\]\(([^)]+)\)", read(path)):
            if link.startswith(("https://", "http://")):
                continue
            name, _, anchor = link.partition("#")
            target = (path.parent / name).resolve() if name else path
            assert target.is_relative_to(ROOT) and target.exists(), (path, link)
            if anchor:
                headings = re.findall(r"^#+ (.+)$", read(target), re.MULTILINE)
                assert anchor in {
                    re.sub(r"[^\w -]", "", h.lower()).replace(" ", "-")
                    for h in headings
                }, (path, link)


def test_indexes_cover_both_languages_and_template_bindings():
    zh = {p for p in TEMPLATES.glob("*.md") if not p.name.endswith(".en.md")}
    assert {english(p) for p in zh} == set(TEMPLATES.glob("*.en.md"))
    prompt = ROOT / "scripts" / "p0-supervisor.tpl"
    markers = r"\{\{[a-z_]+\}\}"
    assert Counter(re.findall(markers, read(prompt))) == Counter(
        re.findall(markers, read(english(prompt)))
    )
    for index in [DOCS / "index.md", DOCS / "index.en.md"]:
        links = {
            (DOCS / link).resolve()
            for link in re.findall(r"\]\(([^)#]+)\)", read(index))
        }
        for path in [*zh, prompt, *GUIDES]:
            if path != DOCS / "index.md":
                assert {path, english(path)} <= links, (index, path)
        assert {ROOT / "LICENSE", DOCS / "license.zh-CN.md"} <= links
