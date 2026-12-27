"""
Unit tests for pandaplot.models.project.project module.

Tests cover the Project class, including:
- Project creation and initialization
- Item management (add, remove, find)
- Hierarchy operations
- Index management and rebuilding
- Serialization and deserialization
- Edge cases and error handling
"""

import uuid

import pytest

from pandaplot.models.project import Project
from pandaplot.models.project.items import Folder, ImageGallery, Item, ItemCollection


# Fixtures
@pytest.fixture
def sample_project():
    """Create a sample project for testing."""
    return Project(name="Test Project", description="A test project")


@pytest.fixture
def sample_item():
    """Create a sample item for testing."""
    return Item(name="Test Item")


@pytest.fixture
def sample_collection():
    """Create a sample collection for testing."""
    return ItemCollection(name="Test Collection")


@pytest.fixture
def populated_project():
    """Create a project with some items for testing."""
    project = Project(name="Populated Project")
    
    # Create some items
    item1 = Item(name="Item 1")
    item2 = Item(name="Item 2")
    collection1 = ItemCollection(name="Collection 1")
    item3 = Item(name="Item 3")
    
    # Add items to project
    project.add_item(item1)
    project.add_item(collection1)
    project.add_item(item2, collection1.id)
    project.add_item(item3, collection1.id)
    
    return project, item1, item2, collection1, item3


class TestProjectInitialization:
    """Test project initialization and basic properties."""
    
    def test_default_initialization(self):
        """Test project creation with default parameters."""
        project = Project()
        
        assert project.name == "Untitled Project"
        assert project.description == ""
        assert project.version == "1.0"
        assert isinstance(project.root, ItemCollection)
        assert project.root.name == "Untitled Project Root"
        assert isinstance(project.items_index, dict)
        assert len(project.items_index) == 0
        assert isinstance(project.metadata, dict)
        assert len(project.metadata) == 0
    
    def test_custom_initialization(self, sample_project):
        """Test project creation with custom parameters."""
        assert sample_project.name == "Test Project"
        assert sample_project.description == "A test project"
        assert sample_project.version == "1.0"
        assert isinstance(sample_project.root, ItemCollection)
        assert sample_project.root.name == "Test Project Root"
        assert isinstance(sample_project.items_index, dict)
        assert len(sample_project.items_index) == 0
        assert isinstance(sample_project.metadata, dict)
        assert len(sample_project.metadata) == 0


class TestItemManagement:
    """Test item addition, removal, and finding operations."""
    
    def test_add_item_to_root(self, sample_project, sample_item):
        """Test adding an item to the root level."""
        sample_project.add_item(sample_item)
        
        assert sample_item.id in sample_project.items_index
        assert sample_project.items_index[sample_item.id] == sample_item
        assert sample_item in sample_project.root.get_items()
        assert sample_item.parent_id == sample_project.root.id
    
    def test_add_item_to_parent(self, sample_project, sample_item, sample_collection):
        """Test adding an item to a specific parent collection."""
        # First add the collection to the project
        sample_project.add_item(sample_collection)
        
        # Then add the item to the collection
        sample_project.add_item(sample_item, sample_collection.id)
        
        assert sample_item.id in sample_project.items_index
        assert sample_project.items_index[sample_item.id] == sample_item
        assert sample_item in sample_collection.get_items()
        assert sample_item.parent_id == sample_collection.id
    
    def test_add_item_to_nonexistent_parent(self, sample_project, sample_item):
        """Test adding an item to a non-existent parent falls back to root."""
        fake_parent_id = str(uuid.uuid4())
        sample_project.add_item(sample_item, fake_parent_id)
        
        assert sample_item.id in sample_project.items_index
        assert sample_item in sample_project.root.get_items()
        assert sample_item.parent_id == sample_project.root.id
    
    def test_add_item_to_non_collection_parent(self, sample_project, sample_item):
        """Test adding an item to a non-collection parent falls back to root."""
        # Add a regular item first
        regular_item = Item(name="Regular Item")
        sample_project.add_item(regular_item)
        
        # Try to add another item to the regular item (not a collection)
        sample_project.add_item(sample_item, regular_item.id)
        
        assert sample_item.id in sample_project.items_index
        assert sample_item in sample_project.root.get_items()
        assert sample_item.parent_id == sample_project.root.id
    
    def test_remove_item(self, populated_project):
        """Test removing an item from the project."""
        project, item1, item2, collection1, _item3 = populated_project
        
        # Remove item from root
        project.remove_item(item1)
        
        assert item1.id not in project.items_index
        assert item1 not in project.root.get_items()
        
        # Remove item from collection
        project.remove_item(item2)
        
        assert item2.id not in project.items_index
        assert item2 not in collection1.get_items()
    
    def test_remove_item_by_id(self, populated_project):
        """Test removing an item by ID."""
        project, item1, _item2, _collection1, _item3 = populated_project
        
        item1_id = item1.id
        project.remove_item_by_id(item1_id)
        
        assert item1_id not in project.items_index
        assert item1 not in project.root.get_items()
    
    def test_remove_nonexistent_item_by_id(self, sample_project):
        """Test removing a non-existent item by ID doesn't raise error."""
        kept = Item(name="Kept")
        sample_project.add_item(kept)
        index_before = dict(sample_project.items_index)

        sample_project.remove_item_by_id(str(uuid.uuid4()))

        assert sample_project.items_index == index_before
        assert sample_project.root.get_items() == [kept]
    
    def test_find_item(self, populated_project):
        """Test finding items by ID."""
        project, item1, item2, collection1, _item3 = populated_project
        
        found_item = project.find_item(item1.id)
        assert found_item == item1
        
        found_collection = project.find_item(collection1.id)
        assert found_collection == collection1
        
        found_nested_item = project.find_item(item2.id)
        assert found_nested_item == item2
    
    def test_find_nonexistent_item(self, sample_project):
        """Test finding a non-existent item returns None."""
        fake_id = str(uuid.uuid4())
        result = sample_project.find_item(fake_id)
        assert result is None


class TestProjectQueries:
    """Test project query operations."""
    
    def test_get_all_items_empty_project(self, sample_project):
        """Test getting all items from an empty project."""
        items = sample_project.get_all_items()
        assert isinstance(items, list)
        assert len(items) == 0
    
    def test_get_all_items_populated_project(self, populated_project):
        """Test getting all items from a populated project."""
        project, item1, item2, collection1, item3 = populated_project
        
        items = project.get_all_items()
        assert len(items) == 4  # item1, item2, collection1, item3
        assert item1 in items
        assert item2 in items
        assert collection1 in items
        assert item3 in items
    
    def test_get_root_items_empty_project(self, sample_project):
        """Test getting root items from an empty project."""
        root_items = sample_project.get_root_items()
        assert isinstance(root_items, list)
        assert len(root_items) == 0
    
    def test_get_root_items_populated_project(self, populated_project):
        """Test getting root items from a populated project."""
        project, item1, item2, collection1, item3 = populated_project
        
        root_items = project.get_root_items()
        assert len(root_items) == 2  # item1 and collection1 are at root
        assert item1 in root_items
        assert collection1 in root_items
        assert item2 not in root_items  # item2 is in collection1
        assert item3 not in root_items  # item3 is in collection1


class TestGetFolderPath:
    """Test Project.get_folder_path -- the parent_id-chain walk used to
    disambiguate same-named datasets in selection UIs (issue #114)."""

    def test_unknown_item_returns_empty(self, sample_project):
        assert sample_project.get_folder_path("does-not-exist") == []

    def test_root_level_item_returns_empty(self, sample_project):
        item = Item(name="Top Level")
        sample_project.add_item(item)
        assert sample_project.get_folder_path(item.id) == []

    def test_single_folder_returns_its_name(self, sample_project):
        folder = ItemCollection(name="Runs")
        item = Item(name="Reading")
        sample_project.add_item(folder)
        sample_project.add_item(item, folder.id)
        assert sample_project.get_folder_path(item.id) == ["Runs"]

    def test_nested_folders_return_top_level_first(self, sample_project):
        outer = ItemCollection(name="Runs")
        inner = ItemCollection(name="Trial 2")
        item = Item(name="Reading")
        sample_project.add_item(outer)
        sample_project.add_item(inner, outer.id)
        sample_project.add_item(item, inner.id)
        assert sample_project.get_folder_path(item.id) == ["Runs", "Trial 2"]


class TestSerialization:
    """Test project serialization and deserialization."""
    
    def test_to_dict_empty_project(self, sample_project):
        """Test serializing an empty project to dictionary."""
        data = sample_project.to_dict()
        
        assert isinstance(data, dict)
        assert data["name"] == "Test Project"
        assert data["description"] == "A test project"
        assert data["version"] == "1.0"
        assert isinstance(data["metadata"], dict)
        assert isinstance(data["root"], dict)
        assert data["root"]["name"] == "Test Project Root"
    
    def test_to_dict_populated_project(self, populated_project):
        """Test serializing a populated project to dictionary."""
        project, _item1, _item2, _collection1, _item3 = populated_project
        
        data = project.to_dict()
        
        assert isinstance(data, dict)
        assert data["name"] == "Populated Project"
        assert isinstance(data["root"], dict)
        # Root should contain serialized items
        assert "items" in data["root"]
        assert isinstance(data["root"]["items"], list)
    
    def test_from_dict_minimal_data(self):
        """Test creating project from minimal dictionary data."""
        data = {
            "name": "Restored Project",
            "description": "A restored project"
        }
        
        project = Project.from_dict(data)
        
        assert project.name == "Restored Project"
        assert project.description == "A restored project"
        assert project.version == "1.0"  # Default value
        assert isinstance(project.metadata, dict)
        assert len(project.metadata) == 0
    
    def test_from_dict_complete_data(self):
        """Test creating project from complete dictionary data."""
        data = {
            "name": "Complete Project",
            "description": "A complete project",
            "version": "2.0",
            "metadata": {"author": "Test User", "tags": ["test", "demo"]}
        }
        
        project = Project.from_dict(data)
        
        assert project.name == "Complete Project"
        assert project.description == "A complete project"
        assert project.version == "2.0"
        assert project.metadata["author"] == "Test User"
        assert project.metadata["tags"] == ["test", "demo"]
    
    def test_from_dict_empty_data(self):
        """Test creating project from empty dictionary."""
        data = {}
        
        project = Project.from_dict(data)
        
        assert project.name == "Untitled Project"  # Default value
        assert project.description == ""  # Default value
        assert project.version == "1.0"  # Default value
        assert isinstance(project.metadata, dict)
        assert len(project.metadata) == 0
    
    def test_serialization_roundtrip(self, sample_project):
        """Test that serialization and deserialization preserve data."""
        # Add some metadata
        sample_project.metadata = {"test": "value", "number": 42}
        
        # Serialize
        data = sample_project.to_dict()
        
        # Deserialize
        restored_project = Project.from_dict(data)
        
        assert restored_project.name == sample_project.name
        assert restored_project.description == sample_project.description
        assert restored_project.version == sample_project.version
        assert restored_project.metadata == sample_project.metadata


class TestStringRepresentation:
    """Test string representation methods."""
    
    def test_str_representation_empty_project(self, sample_project):
        """Test string representation of empty project."""
        str_repr = str(sample_project)
        assert "Project" in str_repr
        assert "Test Project" in str_repr
        assert "items=0" in str_repr
    
    def test_str_representation_populated_project(self, populated_project):
        """Test string representation of populated project."""
        project, _, _, _, _ = populated_project
        
        str_repr = str(project)
        assert "Project" in str_repr
        assert "Populated Project" in str_repr
        assert "items=4" in str_repr
    
    def test_repr_representation(self, sample_project):
        """Test repr representation matches str representation."""
        assert repr(sample_project) == str(sample_project)


class TestEdgeCases:
    """Test edge cases and error conditions."""
    
    def test_add_same_item_twice(self, sample_project, sample_item):
        """Test adding the same item twice (should update index)."""
        sample_project.add_item(sample_item)
        original_count = len(sample_project.items_index)
        
        # Adding the same item again should not increase count
        sample_project.add_item(sample_item)
        
        assert len(sample_project.items_index) == original_count
        assert sample_project.items_index[sample_item.id] == sample_item
    
    def test_remove_item_not_in_project(self, sample_project, sample_item):
        """Test removing an item that's not in the project."""
        # Should not raise an exception
        sample_project.remove_item(sample_item)
        assert len(sample_project.items_index) == 0
    
    def test_add_item_with_duplicate_id(self, sample_project):
        """Test adding items with duplicate IDs."""
        item1 = Item(id="duplicate-id", name="Item 1")
        item2 = Item(id="duplicate-id", name="Item 2")
        
        sample_project.add_item(item1)
        sample_project.add_item(item2)
        
        # The second item should overwrite the first in the index
        assert len(sample_project.items_index) == 1
        assert sample_project.items_index["duplicate-id"] == item2
    
    def test_nested_collections(self, sample_project):
        """Test deeply nested collections."""
        collection1 = ItemCollection(name="Collection 1")
        collection2 = ItemCollection(name="Collection 2")
        collection3 = ItemCollection(name="Collection 3")
        item = Item(name="Deep Item")
        
        sample_project.add_item(collection1)
        sample_project.add_item(collection2, collection1.id)
        sample_project.add_item(collection3, collection2.id)
        sample_project.add_item(item, collection3.id)
        
        assert len(sample_project.items_index) == 4
        assert sample_project.find_item(item.id) == item
        assert item.parent_id == collection3.id
    
    def test_cannot_remove_root_item(self, sample_project):
        """Test that attempting to remove the root item raises ValueError."""
        root_item = sample_project.root
        
        with pytest.raises(ValueError, match="Cannot remove the root item directly"):
            sample_project.remove_item(root_item)
        
        # Root should still be present and unchanged
        assert sample_project.root == root_item
        assert len(sample_project.items_index) == 0  # Root is not in items_index
    
    def test_cannot_remove_root_item_by_id(self, sample_project):
        """Test that attempting to remove the root item by ID raises ValueError."""
        root_id = sample_project.root.id
        original_root = sample_project.root
        
        with pytest.raises(ValueError, match="Cannot remove the root item directly"):
            sample_project.remove_item_by_id(root_id)
        
        # Root should still be present and unchanged
        assert sample_project.root == original_root
        assert sample_project.root.id == root_id
        assert len(sample_project.items_index) == 0  # Root is not in items_index


class TestDetachItem:
    """Test Project.detach_item() -- the non-destructive reparent primitive
    added for #374 (moving a folder used to permanently delete its entire
    descendant subtree, since remove_item() recursively tears down and
    forgets an ItemCollection's children)."""

    def test_detaching_a_leaf_item_removes_it_from_its_parent(self, sample_project):
        folder = ItemCollection(name="Folder")
        item = Item(name="Leaf")
        sample_project.add_item(folder)
        sample_project.add_item(item, folder.id)

        sample_project.detach_item(item)

        assert item not in folder.get_items()
        assert item.parent_id is None
        # Unlike remove_item(), detach_item() doesn't drop the item from the
        # project -- it's meant to be re-added elsewhere.
        assert item.id in sample_project.items_index

    def test_detaching_a_folder_preserves_its_entire_subtree(self, sample_project):
        """The core #374 bug: moving (detach + re-add) a non-empty folder
        must not lose its children, grandchildren, etc."""
        folder = ItemCollection(name="Folder")
        child_note = Item(name="child note")
        child_folder = ItemCollection(name="child folder")
        grandchild = Item(name="grandchild")
        sample_project.add_item(folder)
        sample_project.add_item(child_note, folder.id)
        sample_project.add_item(child_folder, folder.id)
        sample_project.add_item(grandchild, child_folder.id)

        sample_project.detach_item(folder)

        assert folder.parent_id is None
        assert folder.get_items() == [child_note, child_folder]
        assert child_folder.get_items() == [grandchild]
        assert child_note.id in sample_project.items_index
        assert child_folder.id in sample_project.items_index
        assert grandchild.id in sample_project.items_index

    def test_move_via_detach_and_add_preserves_subtree_at_new_location(self, sample_project):
        """End-to-end reproduction of the issue's repro script: detach_item()
        + add_item() (what MoveItemCommand now does) must be a true
        reparent, not a destructive remove_item() + add_item()."""
        old_parent = ItemCollection(name="Old Parent")
        new_parent = ItemCollection(name="New Parent")
        folder = ItemCollection(name="F")
        child = Item(name="child note")
        sample_project.add_item(old_parent)
        sample_project.add_item(new_parent)
        sample_project.add_item(folder, old_parent.id)
        sample_project.add_item(child, folder.id)

        sample_project.detach_item(folder)
        sample_project.add_item(folder, new_parent.id)

        assert folder in new_parent.get_items()
        assert folder not in old_parent.get_items()
        assert folder.parent_id == new_parent.id
        assert folder.get_items() == [child]
        assert child.parent_id == folder.id
        assert child.id in sample_project.items_index

    def test_detach_returns_sibling_index_for_restoring_position(self, sample_project):
        item0 = Item(name="Item 0")
        item1 = Item(name="Item 1")
        item2 = Item(name="Item 2")
        sample_project.add_item(item0)
        sample_project.add_item(item1)
        sample_project.add_item(item2)

        assert sample_project.detach_item(item1) == 1

    def test_detach_item_not_attached_anywhere_returns_none(self, sample_project, sample_item):
        assert sample_project.detach_item(sample_item) is None

    def test_cannot_detach_root_item(self, sample_project):
        with pytest.raises(ValueError, match="Cannot detach the root item"):
            sample_project.detach_item(sample_project.root)


class TestIsItemOrDescendant:
    """Test Project.is_item_or_descendant() -- used by MoveItemCommand to
    reject a move that would attach an item to itself or to one of its own
    descendants. With subtree-preserving detach_item(), such a move would
    otherwise create a cyclic parent/child graph that recursive traversals
    (remove_item(), to_dict(), ...) would loop over forever (#374 review)."""

    def test_false_for_unrelated_item(self, sample_project):
        folder = ItemCollection(name="Folder")
        other = ItemCollection(name="Other")
        sample_project.add_item(folder)
        sample_project.add_item(other)

        assert sample_project.is_item_or_descendant(folder, other.id) is False

    def test_true_for_the_item_itself(self, sample_project):
        folder = ItemCollection(name="Folder")
        sample_project.add_item(folder)

        assert sample_project.is_item_or_descendant(folder, folder.id) is True

    def test_true_for_a_direct_child(self, sample_project):
        folder = ItemCollection(name="Folder")
        child = ItemCollection(name="Child")
        sample_project.add_item(folder)
        sample_project.add_item(child, folder.id)

        assert sample_project.is_item_or_descendant(folder, child.id) is True

    def test_true_for_a_deeply_nested_descendant(self, sample_project):
        folder = ItemCollection(name="Folder")
        child = ItemCollection(name="Child")
        grandchild = ItemCollection(name="Grandchild")
        sample_project.add_item(folder)
        sample_project.add_item(child, folder.id)
        sample_project.add_item(grandchild, child.id)

        assert sample_project.is_item_or_descendant(folder, grandchild.id) is True

    def test_false_for_the_item_parent(self, sample_project):
        """A folder's own parent is not one of its descendants -- moving a
        folder back up to where it already is (a no-op parent-wise) or to
        one of its ancestors must not be rejected."""
        parent = ItemCollection(name="Parent")
        folder = ItemCollection(name="Folder")
        sample_project.add_item(parent)
        sample_project.add_item(folder, parent.id)

        assert sample_project.is_item_or_descendant(folder, parent.id) is False

    def test_false_for_none_candidate(self, sample_project):
        folder = ItemCollection(name="Folder")
        sample_project.add_item(folder)

        assert sample_project.is_item_or_descendant(folder, None) is False


class TestComplexScenarios:
    """Test complex real-world scenarios."""
    
    def test_project_reorganization(self, sample_project):
        """Test moving items between collections."""
        # Create structure: Root -> Collection1 -> Item1, Item2
        #                        -> Collection2 -> Item3
        collection1 = ItemCollection(name="Collection 1")
        collection2 = ItemCollection(name="Collection 2")
        item1 = Item(name="Item 1")
        item2 = Item(name="Item 2")
        item3 = Item(name="Item 3")
        
        sample_project.add_item(collection1)
        sample_project.add_item(collection2)
        sample_project.add_item(item1, collection1.id)
        sample_project.add_item(item2, collection1.id)
        sample_project.add_item(item3, collection2.id)
        
        # Move item2 from collection1 to collection2
        sample_project.remove_item(item2)
        sample_project.add_item(item2, collection2.id)
        
        assert item2 not in collection1.get_items()
        assert item2 in collection2.get_items()
        assert item2.parent_id == collection2.id
        assert len(sample_project.items_index) == 5
    
    def test_bulk_operations(self, sample_project):
        """Test adding and removing many items."""
        items = [Item(name=f"Item {i}") for i in range(100)]
        
        # Add all items
        for item in items:
            sample_project.add_item(item)
        
        assert len(sample_project.items_index) == 100
        assert len(sample_project.get_all_items()) == 100
        assert len(sample_project.get_root_items()) == 100
        
        # Remove half the items
        for item in items[:50]:
            sample_project.remove_item(item)
        
        assert len(sample_project.items_index) == 50
        assert len(sample_project.get_all_items()) == 50
        assert len(sample_project.get_root_items()) == 50
    
    def test_project_with_metadata(self, sample_project):
        """Test project with extensive metadata."""
        sample_project.metadata = {
            "author": "Test Author",
            "created_date": "2023-01-01",
            "tags": ["analysis", "visualization", "demo"],
            "settings": {
                "theme": "dark",
                "auto_save": True,
                "backup_count": 5
            },
            "custom_fields": {
                "priority": "high",
                "status": "active"
            }
        }
        
        # Test serialization preserves complex metadata
        data = sample_project.to_dict()
        restored_project = Project.from_dict(data)
        
        assert restored_project.metadata["author"] == "Test Author"
        assert restored_project.metadata["tags"] == ["analysis", "visualization", "demo"]
        assert restored_project.metadata["settings"]["theme"] == "dark"
        assert restored_project.metadata["custom_fields"]["priority"] == "high"


class TestProjectSchemaVersion:
    """New projects start at the current schema version; projects loaded
    from a dict that predates this field default to version 0, so the
    migration runner (added in a later task) knows to bring them up to
    date."""

    def test_new_project_defaults_to_current_schema_version(self):
        from pandaplot.models.migrations.schema_version import CURRENT_SCHEMA_VERSION

        project = Project(name="Fresh Project")

        assert project.schema_version == CURRENT_SCHEMA_VERSION

    def test_to_dict_includes_schema_version(self):
        from pandaplot.models.migrations.schema_version import CURRENT_SCHEMA_VERSION

        project = Project(name="Fresh Project")

        data = project.to_dict()

        assert data["schema_version"] == CURRENT_SCHEMA_VERSION

    def test_from_dict_defaults_missing_schema_version_to_zero(self):
        legacy_data = {"name": "Old Project", "description": ""}

        project = Project.from_dict(legacy_data)

        assert project.schema_version == 0

    def test_from_dict_round_trips_schema_version(self):
        project = Project.from_dict({"name": "P", "description": "", "schema_version": 3})

        assert project.schema_version == 3


def test_remove_item_by_id_removes_an_empty_folder():
    """An empty folder has len() == 0, so a truthiness check skipped it."""
    project = Project(name="P")
    folder = Folder(name="Empty")
    project.add_item(folder)

    project.remove_item_by_id(folder.id)

    assert project.find_item(folder.id) is None


def test_count_items_covers_every_level_and_keeps_folders_apart():
    project = Project(name="P")
    assert project.count_items() == (0, 0)
    outer = Folder(id="outer", name="Outer")
    project.add_item(outer)
    project.add_item(Folder(id="inner", name="Inner"), parent_id="outer")
    project.add_item(Item(name="deep"), parent_id="inner")
    project.add_item(ImageGallery(id="gallery", name="Empty gallery"))

    assert project.count_items() == (2, 2)

    project.remove_item(outer)
    assert project.count_items() == (1, 0)


if __name__ == "__main__":
    pytest.main([__file__])
