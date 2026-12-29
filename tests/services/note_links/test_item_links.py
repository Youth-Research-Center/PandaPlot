"""The item link syntax and how rendered note HTML shows item links (#615)."""

import pytest

from pandaplot.services.note_links.item_links import (
    BROKEN_ITEM_LINK_TOOLTIP,
    ItemLinkTarget,
    contains_item_link,
    item_link_markdown,
    make_item_link_url,
    parse_item_link_url,
    render_item_links,
)
from pandaplot.services.note_render.latex_markdown_renderer import render_body_html

DATASET = ItemLinkTarget(item_id="ds-1", name="Raw data", item_type="dataset", kind_label="Dataset")
CHART = ItemLinkTarget(item_id="ch-1", name="Pendulum fit", item_type="chart", kind_label="Chart")
TARGETS = {target.item_id: target for target in (DATASET, CHART)}

BROKEN_TITLE = BROKEN_ITEM_LINK_TOOLTIP.replace("'", "&#x27;")


def _render(source: str, *, interactive: bool = True, targets: dict[str, ItemLinkTarget] | None = None) -> str:
    lookup = TARGETS if targets is None else targets
    return render_body_html(source, resolve_item_link=lookup.get, interactive_item_links=interactive)


def test_url_round_trips_through_make_and_parse():
    url = make_item_link_url("6f1c2d3e-0000-4000-8000-123456789abc")

    assert url == "pandaplot://item/6f1c2d3e-0000-4000-8000-123456789abc"
    assert parse_item_link_url(url) == "6f1c2d3e-0000-4000-8000-123456789abc"


@pytest.mark.parametrize(
    "url",
    [
        "pandaplot://item/",
        "pandaplot://item/a b",
        "pandaplot://item/a/b",
        "pandaplot://item/../x",
        "pandaplot://item/a?x=1",
        "pandaplot://item/a#frag",
        "pandaplot://item/" + "a" * 129,
        "PANDAPLOT://item/abc",
        "pandaplot://ITEM/abc",
        "pandaplot://items/abc",
        "pandaplot:item/abc",
        "https://item/abc",
        "https://example.com/pandaplot://item/abc",
        " pandaplot://item/abc",
    ],
)
def test_parsing_is_strict(url):
    assert parse_item_link_url(url) is None


@pytest.mark.parametrize("item_id", ["", "a b", "a/b", "x?"])
def test_making_a_url_rejects_an_invalid_id(item_id):
    with pytest.raises(ValueError, match="Not a valid item id"):
        make_item_link_url(item_id)


def test_markdown_stores_the_id_and_the_current_name():
    assert item_link_markdown(DATASET) == "[Raw data](pandaplot://item/ds-1)"


def test_markdown_text_cannot_break_the_link_or_render_as_markup():
    target = ItemLinkTarget(item_id="ds-1", name="a [b] `c` $5 *d* <i>e\\", item_type="dataset", kind_label="Dataset")

    markdown = item_link_markdown(target)

    assert markdown == "[a (b) \\`c\\` \\$5 \\*d\\* &lt;i>e\\\\](pandaplot://item/ds-1)"
    # Broken, the stored text shows as written (with the brackets replaced) instead of as code, math or emphasis.
    html = _render(f"See {markdown} now", targets={})
    assert f'<s class="item-link-broken" title="{BROKEN_TITLE}">a (b) `c` $5 *d* &lt;i&gt;e\\</s>' in html


def test_markdown_of_an_unnamed_item_uses_a_readable_placeholder():
    unnamed = ItemLinkTarget(item_id="ds-1", name="  \n ", item_type="dataset", kind_label="Dataset")

    assert item_link_markdown(unnamed) == "[Untitled dataset](pandaplot://item/ds-1)"


def test_contains_item_link_is_a_cheap_substring_check():
    assert contains_item_link("x [a](pandaplot://item/ds-1)")
    assert not contains_item_link("no links, only [web](https://example.com)")


def test_a_resolved_link_shows_the_current_name_and_stays_clickable():
    html = _render("Outliers in [Old name](pandaplot://item/ds-1).")

    assert '<a class="item-link" href="pandaplot://item/ds-1" title="Dataset: Raw data">Raw data</a>' in html
    assert "Old name" not in html


def test_a_broken_link_shows_the_stored_text_struck_through_with_a_tooltip_and_no_anchor():
    html = _render("See [Deleted chart](pandaplot://item/gone-1) and [Old name](pandaplot://item/ds-1).")

    assert f'<s class="item-link-broken" title="{BROKEN_TITLE}">Deleted chart</s>' in html
    assert 'href="pandaplot://item/gone-1"' not in html
    # Only the broken one: the resolved link next to it is unaffected.
    assert '<a class="item-link" href="pandaplot://item/ds-1" title="Dataset: Raw data">Raw data</a>' in html
    assert html.count("<s ") == 1


@pytest.mark.parametrize("target", ["pandaplot://item/a%20b", "pandaplot://other/ds-1", "PandaPlot://Item/ds-1", "pandaplot:ds-1"])
def test_a_malformed_pandaplot_link_is_broken_not_clickable(target):
    html = _render(f"See [text]({target}).")

    assert "<a " not in html
    assert f'<s class="item-link-broken" title="{BROKEN_TITLE}">text</s>' in html


def test_web_links_and_code_are_left_alone():
    source = "[site](https://example.com) and `[code](pandaplot://item/ds-1)`\n\n```\n[x](pandaplot://item/ds-1)\n```"

    html = _render(source)

    assert '<a href="https://example.com">site</a>' in html
    assert "<code>[code](pandaplot://item/ds-1)</code>" in html
    assert "[x](pandaplot://item/ds-1)" in html
    assert "item-link" not in html


def test_links_next_to_emoji_and_several_links_render_independently():
    html = _render("😀 [a](pandaplot://item/ds-1) 🧪 [b](pandaplot://item/ch-1) and [a again](pandaplot://item/ds-1)")

    assert html.count('href="pandaplot://item/ds-1"') == 2
    assert html.count('href="pandaplot://item/ch-1"') == 1
    assert "😀 <a" in html
    assert '🧪 <a class="item-link" href="pandaplot://item/ch-1" title="Chart: Pendulum fit">Pendulum fit</a>' in html


def test_a_name_with_html_is_escaped():
    target = ItemLinkTarget(item_id="ds-1", name='<b>"x" & y</b>', item_type="dataset", kind_label="Dataset")

    html = _render("[a](pandaplot://item/ds-1)", targets={"ds-1": target})

    assert '>&lt;b&gt;"x" &amp; y&lt;/b&gt;</a>' in html
    assert 'title="Dataset: &lt;b&gt;&quot;x&quot; &amp; y&lt;/b&gt;"' in html


def test_reference_style_and_raw_html_item_links_are_rewritten_too():
    source = "[ref link][r] and <a href='pandaplot://item/gone'>raw</a>\n\n[r]: pandaplot://item/ds-1"

    html = _render(source)

    assert '<a class="item-link" href="pandaplot://item/ds-1" title="Dataset: Raw data">Raw data</a>' in html
    assert f'<s class="item-link-broken" title="{BROKEN_TITLE}">raw</s>' in html


def test_plain_text_mode_shows_current_names_and_stored_text_without_any_link():
    html = _render("[Old](pandaplot://item/ds-1), [Gone](pandaplot://item/gone-1), [web](https://example.com)", interactive=False)

    assert "<p>Raw data, Gone, " in html
    assert "<s" not in html
    assert "pandaplot:" not in html
    assert '<a href="https://example.com">web</a>' in html


def test_without_a_project_links_render_as_their_stored_text():
    html = render_body_html("See [Raw data](pandaplot://item/ds-1).")

    assert html == "<p>See Raw data.</p>"


def test_render_item_links_leaves_html_without_item_links_untouched():
    html = '<p><a href="https://example.com">x</a></p>'

    assert render_item_links(html, resolve=TARGETS.get, interactive=True) is html
