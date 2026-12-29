"""The documentation site: what `zensical build --strict` does not check."""

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DOCS = ROOT / "docs"
LIST_ITEM = re.compile(r"^( *)(?:[-*+]|\d+\.) +\S")


def _pages() -> list[Path]:
    """Every published page; mkdocs.yml excludes docs/design/, and git ignores the other two folders."""
    unpublished = {"design", "superpowers", "temp"}
    return [page for page in sorted(DOCS.rglob("*.md")) if page.relative_to(DOCS).parts[0] not in unpublished]


def _list_problems(text: str) -> list[int]:
    """Return the numbers of the lines whose list item Python-Markdown would not render as one."""
    problems = []
    previous = ""
    in_fence = False
    in_list = False
    for number, line in enumerate(text.splitlines(), start=1):
        if line.strip().startswith("```"):
            in_fence = not in_fence
        elif not in_fence:
            item = LIST_ITEM.match(line)
            if item:
                after_paragraph = bool(previous.strip()) and not in_list and not previous.startswith("#")
                if after_paragraph or len(item[1]) % 4:
                    problems.append(number)
                in_list = True
            elif line.strip() and not line.startswith(" ") and not previous.strip():
                in_list = False
        previous = line
    return problems


def test_list_check_finds_the_lists_that_the_site_would_not_render() -> None:
    assert _list_problems("Steps:\n1. one\n") == [2]
    assert _list_problems("1. one\n   - nested\n") == [2]
    assert _list_problems("# Steps\n- one\n    - nested\n\nText\n\n- two\n```\nx\n- code\n```\n") == []


def test_every_list_renders_on_the_site() -> None:
    problems = {str(page.relative_to(ROOT)): lines for page in _pages() if (lines := _list_problems(page.read_text(encoding="utf-8")))}

    assert not problems, f"Add a blank line before these lists, or indent nested items by 4 spaces: {problems}"


def test_every_page_is_in_the_navigation() -> None:
    nav = set(re.findall(r"^ +- [^:\n]+: (\S+\.md)$", (ROOT / "mkdocs.yml").read_text(encoding="utf-8"), re.MULTILINE))

    assert nav == {page.relative_to(DOCS).as_posix() for page in _pages()}
