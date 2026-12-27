
import logging
from typing import Any

from pandaplot.models.migrations.schema_version import CURRENT_SCHEMA_VERSION
from pandaplot.models.project.example_info import ExampleInfo
from pandaplot.models.project.items import Item, ItemCollection
from pandaplot.utils.errors import UserFacingError


class Project:
    """
    Represents a project containing a hierarchical structure of items.
    
    The project uses a unified Item-based system where all content
    (notes, datasets, charts, folders) are items in a hierarchy.
    """
    
    def __init__(self, name: str = "Untitled Project", description: str = ""):
        self.logger = logging.getLogger(self.__class__.__name__)
        self.name = name
        # The project's notes, as long Markdown text (#597).
        self.description = description
        # Settings used when the project is listed as an example (#608).
        self.example_info: ExampleInfo = ExampleInfo()
        # PNG bytes. Not part of to_dict(): ProjectDataManager stores it as the reserved zip entry "cover.png" (#598).
        self.cover_image: bytes | None = None
        
        # Main project hierarchy - root is an ItemCollection
        self.root: ItemCollection = ItemCollection(name=f"{name} Root")
        
        # Flat lookup for quick item access by ID
        self.items_index: dict[str, Item] = {}
        
        # Project metadata
        self.metadata: dict[str, Any] = {}
        self.version = "1.0"
        self.schema_version: int = CURRENT_SCHEMA_VERSION
        self.project_file_path: str | None = None

        # IDs of items that ProjectDataManager.load() failed to deserialize
        # and silently dropped from the hierarchy. Not persisted (see
        # to_dict/from_dict) -- runtime-only so callers of load() can warn
        # the user instead of the failure only showing up in the log.
        self.failed_item_ids: list[str] = []

    def add_item(self, item: Item, parent_id: str | None = None, index: int | None = None) -> None:
        """Add an item to the project hierarchy.

        `index`, when given, inserts the item at that position among its new
        siblings instead of appending it (see ItemCollection.add_item()).
        A non-collection parent resolves to its nearest ancestor collection;
        missing or cyclic parent chains fall back to the root.
        Re-adding an attached item moves it from its previous collection,
        or reorders it within the same collection.

        Raises:
            ValueError: If the item's subtree reuses an id already in the
                project (the root id included; held by a different item; the added item itself may still
                overwrite one) or within the subtree, or
                a descendant's parent_id does not match its container. The
                project is left unchanged. Also raised if the destination
                would attach the item to itself or one of its descendants.
        """
        self._validate_subtree(item)
        parent = self.root if parent_id is None else self.find_item(parent_id)
        visited: set[str] = set()
        while parent is not None and not isinstance(parent, ItemCollection):
            if parent.id in visited:
                parent = None
                break
            visited.add(parent.id)
            parent = self.find_item(parent.parent_id) if parent.parent_id is not None else None
        if parent is None:
            self.logger.warning("No ancestor collection for parent %s; adding item %s to root", parent_id, item.id)
            parent = self.root
        if self.is_item_or_descendant(item, parent.id):
            raise UserFacingError("Cannot attach an item to itself or its descendants")
        if not parent.accepts_item(item):
            raise UserFacingError(f"Collection '{parent.name}' does not accept this type of item")
        previous_parent = self._find_parent_collection(item)
        if previous_parent is not None and previous_parent.get_item_by_id(item.id) is item:
            previous_parent.remove_item(item)
        parent.add_item(item, index=index)

        # Index the full subtree when restoring or attaching a collection.
        self._index_item_subtree(item)

    def _validate_subtree(self, item: Item) -> None:
        """Check that indexing `item`'s subtree cannot clobber other items or
        record inconsistent parent references."""
        seen: set[str] = set()
        stack: list[Item] = [item]
        while stack:
            current = stack.pop()
            if current.id in seen:
                raise ValueError(f"Duplicate item id '{current.id}' within the added subtree")
            seen.add(current.id)
            # The root is not in items_index, but find_item() always resolves its
            # id to the root, so a subtree item reusing it would be unreachable.
            if current.id == self.root.id:
                raise ValueError(f"Item id '{current.id}' is the project root id")
            existing = self.items_index.get(current.id)
            # The added item itself keeps the long-standing overwrite behaviour
            # for a duplicate id; only descendants must not clobber other items.
            if current is not item and existing is not None and existing is not current:
                raise ValueError(f"Item id '{current.id}' is already used by another item in the project")
            if isinstance(current, ItemCollection):
                for child in current.get_items():
                    if child.parent_id != current.id:
                        raise ValueError(f"Item '{child.id}' has parent_id '{child.parent_id}', expected '{current.id}'")
                    stack.append(child)

    def _index_item_subtree(self, item: Item) -> None:
        self.items_index[item.id] = item
        if isinstance(item, ItemCollection):
            for child in item.get_items():
                self._index_item_subtree(child)

    def _find_parent_collection(self, item: Item) -> ItemCollection | None:
        """Return the ItemCollection currently holding `item` (its parent, or
        root when parent_id is unset or is the root), or None if its
        recorded parent_id doesn't resolve to a real collection."""
        if item.parent_id and item.parent_id != self.root.id:
            parent = self.find_item(item.parent_id)
            if parent is not None and isinstance(parent, ItemCollection):
                return parent
            return None
        return self.root

    def remove_item(self, item: Item):
        """Remove an item -- and, for an ItemCollection, its entire subtree
        -- from the project hierarchy. Descendants are dropped from
        items_index too, so this is only for actually deleting an item, not
        for reparenting one (use detach_item() + add_item() for that)."""
        if item.id == self.root.id:
            raise ValueError("Cannot remove the root item directly.")

        # If this is a collection, recursively remove all child items first
        if isinstance(item, ItemCollection):
            # Make a copy of the items list to avoid modification during iteration
            child_items = list(item.get_items())
            for child_item in child_items:
                self.remove_item(child_item)

        parent = self._find_parent_collection(item)
        if parent is not None:
            parent.remove_item(item)

        # Remove from index
        if item.id in self.items_index:
            del self.items_index[item.id]

    def is_item_or_descendant(self, item: Item, candidate_id: str | None) -> bool:
        """True if `candidate_id` refers to `item` itself, or to a descendant
        of `item` nested anywhere inside its subtree. Used to reject a move
        that would attach `item` to itself or to one of its own children --
        e.g. moving `folder` under its own `child_folder` -- which would
        otherwise create a cyclic parent/child graph (#374 review)."""
        if candidate_id is None:
            return False
        cursor_id: str | None = candidate_id
        visited: set[str] = set()
        while cursor_id is not None and cursor_id != self.root.id:
            if cursor_id == item.id:
                return True
            if cursor_id in visited:
                # Already-cyclic elsewhere in the hierarchy; don't loop forever.
                break
            visited.add(cursor_id)
            cursor = self.find_item(cursor_id)
            if cursor is None:
                break
            cursor_id = cursor.parent_id
        return False

    def detach_item(self, item: Item) -> int | None:
        """Detach `item` from its current parent so it can be reparented
        elsewhere with add_item(), e.g. by MoveItemCommand.

        Unlike remove_item(), this does not recurse into an ItemCollection's
        own `items` -- its descendants (and their entries in items_index)
        are left completely intact, so re-adding `item` elsewhere restores
        its whole subtree instead of silently dropping it (#374).

        Returns the index `item` held among its former siblings (or None if
        it wasn't attached anywhere), so callers can restore its exact
        position with add_item(index=...).
        """
        if item.id == self.root.id:
            raise ValueError("Cannot detach the root item.")

        parent = self._find_parent_collection(item)
        if parent is None:
            self.logger.warning(
                f"Parent {item.parent_id} of item {item.id} not found or not a collection during detach"
            )
            return None
        return parent.remove_item(item)
    
    def take_out_item(self, item: Item) -> None:
        """Remove `item` and its subtree from the project like remove_item(),
        but leave the subtree itself assembled, so that the same object can be
        passed to add_item() again."""
        self.detach_item(item)
        stack: list[Item] = [item]
        while stack:
            current = stack.pop()
            if self.items_index.get(current.id) is current:
                del self.items_index[current.id]
            if isinstance(current, ItemCollection):
                stack.extend(current.get_items())

    def remove_item_by_id(self, item_id: str):
        """Remove an item by ID from the project."""
        if item_id == self.root.id:
            raise ValueError("Cannot remove the root item directly.")
        
        item = self.find_item(item_id)
        # Not truthiness: an empty folder or gallery has len() == 0.
        if item is not None:
            self.remove_item(item)
    
    def find_item(self, item_id: str) -> Item | None:
        """Find an item by ID in the project."""
        if item_id == self.root.id:
            return self.root
        return self.items_index.get(item_id)
    
    def get_all_items(self) -> list[Item]:
        """Get all items in the project (flat list)."""
        return list(self.items_index.values())
    
    def get_root_items(self) -> list[Item]:
        """Get items at the root level."""
        return self.root.get_items()

    def get_folder_path(self, item_id: str) -> list[str]:
        """Names of the folders containing `item_id`, top-level first.

        Empty if the item is unknown or sits directly under the project root.
        """
        item = self.find_item(item_id)
        if item is None:
            return []
        path: list[str] = []
        cursor_parent_id = item.parent_id
        while cursor_parent_id and cursor_parent_id != self.root.id:
            parent = self.find_item(cursor_parent_id)
            if parent is None:
                break
            path.append(parent.name)
            cursor_parent_id = parent.parent_id
        path.reverse()
        return path
     
    def accept_visitor(self, visitor, parent_context=None):
        """
        Accept a visitor to traverse the project hierarchy.
        
        Args:
            visitor: The visitor object that implements visit methods
            parent_context: Optional context to pass to the visitor
            
        Returns:
            Result from the visitor
        """
        return visitor.build_tree(self.root, parent_context)
    
    def to_dict(self) -> dict[str, Any]:
        """Convert project to dictionary for serialization."""
        return {
            "name": self.name,
            "description": self.description,
            "example": self.example_info.to_dict(),
            "root": self.root.to_dict(),
            "metadata": self.metadata,
            "version": self.version,
            "schema_version": self.schema_version,
            "path": self.project_file_path
        }
        
    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> "Project":
        """Create a project from dictionary, without its items.

        Restores the project's own fields only; ProjectDataManager rebuilds the item tree.
        """
        project = cls(
            name=data.get("name", "Untitled Project"),
            description=data.get("description", "")
        )
        project.example_info = ExampleInfo.from_dict(data.get("example"))
        project.metadata = data.get("metadata", {})
        project.version = data.get("version", "1.0")
        project.schema_version = data.get("schema_version", 0)
        project.project_file_path = data.get("path", None)

        return project
        
    def __str__(self):
        return f"Project(name='{self.name}', items={len(self.items_index)})"
        
    def __repr__(self):
        return self.__str__()
