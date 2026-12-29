"""Which project items an item link can point at, and resolving links against a project."""

from dataclasses import dataclass

from pandaplot.models.project.items import Chart, Dataset, Image, ImageGallery, Item, Note, Sketch
from pandaplot.models.project.project import Project
from pandaplot.services.note_links.item_links import ItemLinkResolver, ItemLinkTarget
from pandaplot.utils.item_display_options import disambiguated_display_options


@dataclass(frozen=True)
class _LinkKind:
    item_class: type[Item]
    item_type: str
    label: str


# The item kinds a link can point at, in the order the picker lists them. Folders are not linkable: they have no tab.
_LINK_KINDS: tuple[_LinkKind, ...] = (
    _LinkKind(Dataset, "dataset", "Dataset"),
    _LinkKind(Chart, "chart", "Chart"),
    _LinkKind(Note, "note", "Note"),
    _LinkKind(Sketch, "sketch", "Sketch"),
    _LinkKind(ImageGallery, "imagegallery", "Image gallery"),
    _LinkKind(Image, "image", "Image"),
)


@dataclass(frozen=True)
class ItemLinkOption:
    """One entry of the item link picker.

    Attributes:
        target: The item the entry links to.
        label: The item's name, followed by its folder path when another item of the same kind has the same name.
    """

    target: ItemLinkTarget
    label: str


def _link_kind(item: Item | None) -> _LinkKind | None:
    if item is None:
        return None
    return next((kind for kind in _LINK_KINDS if isinstance(item, kind.item_class)), None)


def link_target_for_item(item: Item | None) -> ItemLinkTarget | None:
    """Return the link target describing `item`, or None if a link cannot point at it (folders, the project root)."""
    kind = _link_kind(item)
    if item is None or kind is None:
        return None
    return ItemLinkTarget(item_id=item.id, name=item.name, item_type=kind.item_type, kind_label=kind.label)


def resolve_item_link(project: Project | None, item_id: str) -> ItemLinkTarget | None:
    """Return what the link to `item_id` points at in `project`, or None if it is broken (no such item, or not linkable)."""
    if project is None:
        return None
    return link_target_for_item(project.find_item(item_id))


def project_link_resolver(project: Project | None) -> ItemLinkResolver:
    """Return a resolver that looks item ids up in `project` at the time each link is rendered."""
    return lambda item_id: resolve_item_link(project, item_id)


def item_to_open(project: Project | None, item_id: str) -> Item | None:
    """Return the item whose tab clicking a link to `item_id` opens, or None if the link is broken.

    That is the linked item itself, except for an image, which has no tab of its own: its gallery opens instead, as
    when the image is double-clicked in the Project Explorer.
    """
    if project is None:
        return None
    item = project.find_item(item_id)
    if link_target_for_item(item) is None:
        return None
    if isinstance(item, Image):
        gallery = project.find_item(item.parent_id) if item.parent_id else None
        return gallery if isinstance(gallery, ImageGallery) else None
    return item


def item_link_options(project: Project | None, *, exclude_item_id: str | None = None) -> list[ItemLinkOption]:
    """Return every item of `project` a link can point at, grouped by kind and sorted by label within each kind.

    Duplicate names are allowed, so a name shared by two items of the same kind is followed by the item's folder
    path (see `disambiguated_display_options`).

    Args:
        project: The project to list; None lists nothing.
        exclude_item_id: An item to leave out, such as the note being edited.
    """
    if project is None:
        return []
    all_items = project.get_all_items()
    options: list[ItemLinkOption] = []
    for kind in _LINK_KINDS:
        items = [item for item in all_items if item.id != exclude_item_id and _link_kind(item) is kind]
        targets = {item.id: link_target_for_item(item) for item in items}
        kind_options = [
            ItemLinkOption(target=target, label=label if target.name.strip() else target.display_name)
            for item_id, label in disambiguated_display_options(items, project)
            if (target := targets[item_id]) is not None
        ]
        options.extend(sorted(kind_options, key=lambda option: option.label.casefold()))
    return options
