"""The item link syntax in note Markdown, and how rendered links look.

An item link is a normal Markdown link whose target names a project item by id::

    [Raw data](pandaplot://item/6f1c2d3e-...)

The text in brackets is the item's name when the link was inserted. It is never used to find the item: renaming or
moving the item keeps the link working, and the rendered note shows the item's current name. The stored text is
only shown when the item no longer exists (a broken link), and it keeps the Markdown readable as plain text.

This module only depends on the standard library, so the Markdown renderer can use it without importing the
project model; resolving ids against a project lives in `item_link_targets`.
"""

import html
import re
from collections.abc import Callable
from dataclasses import dataclass

ITEM_LINK_SCHEME = "pandaplot"
ITEM_LINK_PREFIX = f"{ITEM_LINK_SCHEME}://item/"
BROKEN_ITEM_LINK_TOOLTIP = "The linked item no longer exists in this project."

# Item ids are uuid4 strings; ids in tests and hand-written files use letters, digits, "-" and "_". Anything else
# (path separators, query strings, spaces, an empty id) is not an item link.
_ITEM_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,128}")

# What Python-Markdown makes of an inline or reference link: <a href="..." title="...">text</a>. Raw HTML anchors in
# a note are matched too, with single-quoted or unquoted href values, so no pandaplot link is left clickable unchecked.
_ANCHOR_RE = re.compile(r"<a\b(?P<attrs>[^>]*)>(?P<inner>.*?)</a\s*>", re.DOTALL | re.IGNORECASE)
_HREF_RE = re.compile(r"""\bhref\s*=\s*(?:"(?P<double>[^"]*)"|'(?P<single>[^']*)'|(?P<bare>[^\s>]+))""", re.IGNORECASE)
_TAG_RE = re.compile(r"<[^>]*>")
_SCHEME_RE = re.compile(rf"{ITEM_LINK_SCHEME}:", re.IGNORECASE)

# Characters that would change how the stored link text renders or break the link: brackets end the text early (and
# have no reliable escape), a backslash or backtick could swallow the closing bracket, "$" starts an equation, "*"
# emphasis, and "<" raw HTML. "_" is left alone: Markdown ignores it inside words, which keeps names such as
# "raw_data" readable in the source.
_LINK_TEXT_REPLACEMENTS = str.maketrans({
    "[": "(",
    "]": ")",
    "\\": "\\\\",
    "`": "\\`",
    "$": "\\$",
    "*": "\\*",
    "<": "&lt;",
})


@dataclass(frozen=True)
class ItemLinkTarget:
    """The project item an item link points at.

    Attributes:
        item_id: The item's id.
        name: The item's current name.
        item_type: The item type key used for icons, such as ``"dataset"`` (see `item_icon`).
        kind_label: What the item is, for people: ``"Dataset"``, ``"Image gallery"``.
    """

    item_id: str
    name: str
    item_type: str
    kind_label: str

    @property
    def display_name(self) -> str:
        """The name to show for the item; an item without a name reads as "Untitled <kind>"."""
        return " ".join(self.name.split()) or f"Untitled {self.kind_label.lower()}"


ItemLinkResolver = Callable[[str], ItemLinkTarget | None]


def is_valid_item_id(item_id: str) -> bool:
    """Whether `item_id` only uses the characters an item id can have."""
    return _ITEM_ID_RE.fullmatch(item_id) is not None


def make_item_link_url(item_id: str) -> str:
    """Return the link target for the item with id `item_id`.

    Raises:
        ValueError: If `item_id` is not a valid item id.
    """
    if not is_valid_item_id(item_id):
        raise ValueError(f"Not a valid item id for a link: {item_id!r}")
    return f"{ITEM_LINK_PREFIX}{item_id}"


def parse_item_link_url(url: str) -> str | None:
    """Return the item id `url` links to, or None if it is not an item link.

    Parsing is strict: the scheme and host must be exactly ``pandaplot://item/`` and the id must be a valid item id,
    with nothing after it.
    """
    if not url.startswith(ITEM_LINK_PREFIX):
        return None
    item_id = url[len(ITEM_LINK_PREFIX):]
    return item_id if is_valid_item_id(item_id) else None


def item_link_markdown(target: ItemLinkTarget) -> str:
    """Return the Markdown for a link to `target`, with its current name as the stored text."""
    text = target.display_name.translate(_LINK_TEXT_REPLACEMENTS)
    return f"[{text}]({make_item_link_url(target.item_id)})"


def contains_item_link(source: str) -> bool:
    """Whether the Markdown `source` may contain an item link: a cheap check before re-rendering on project changes."""
    return ITEM_LINK_PREFIX in source


def _href(attrs: str) -> str | None:
    match = _HREF_RE.search(attrs)
    if match is None:
        return None
    value = match.group("double") if match.group("double") is not None else match.group("single")
    if value is None:
        value = match.group("bare")
    return html.unescape(value).strip()


def render_item_links(body_html: str, *, resolve: ItemLinkResolver | None = None, interactive: bool = False) -> str:
    """Rewrite the item links in rendered note HTML.

    Every anchor whose target uses the ``pandaplot`` scheme is replaced; other links are left alone.

    Args:
        body_html: HTML rendered from note Markdown.
        resolve: Looks up the target of an item id in the open project; None when no project is open (the examples
            browser shows an example's notes without opening it).
        interactive: True for a preview the user can click in. A link that resolves becomes a link showing the item's
            current name, and a broken link (deleted item, malformed link) is struck through with a tooltip and is
            not clickable. False for export and read-only views: every item link becomes plain text, the current name
            if it resolves and the stored text otherwise.

    Returns:
        The HTML with every item link rewritten.
    """
    if not _SCHEME_RE.search(body_html):
        return body_html

    def _rewrite(match: re.Match) -> str:
        href = _href(match.group("attrs"))
        if href is None or not href.lower().startswith(f"{ITEM_LINK_SCHEME}:"):
            return match.group(0)
        stored_text = html.unescape(_TAG_RE.sub("", match.group("inner")))
        item_id = parse_item_link_url(href)
        target = resolve(item_id) if item_id is not None and resolve is not None else None
        if not interactive:
            return html.escape(target.display_name if target is not None else stored_text, quote=False)
        if target is None:
            return f'<s class="item-link-broken" title="{html.escape(BROKEN_ITEM_LINK_TOOLTIP)}">{html.escape(stored_text, quote=False)}</s>'
        tooltip = html.escape(f"{target.kind_label}: {target.display_name}")
        return (
            f'<a class="item-link" href="{make_item_link_url(target.item_id)}" title="{tooltip}">'
            f"{html.escape(target.display_name, quote=False)}</a>"
        )

    return _ANCHOR_RE.sub(_rewrite, body_html)
