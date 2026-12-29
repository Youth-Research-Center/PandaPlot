"""Tests for TabContextStore, the per-tab bookkeeping behind the sidebar panels' saved inputs (#548)."""
from pandaplot.gui.components.sidebar.panels.tab_context_store import TabContextStore

DATASET_TABS = frozenset({"dataset"})


def test_key_for_accepts_only_scoped_tab_types_with_an_id():
    key_for = TabContextStore.key_for

    assert key_for({"tab_type": "dataset", "tab_id": "d1"}, DATASET_TABS) == ("dataset", "d1")
    assert key_for({"tab_type": "chart", "tab_id": "c1"}, DATASET_TABS) is None
    assert key_for({"tab_type": "dataset", "tab_id": ""}, DATASET_TABS) is None
    assert key_for({"tab_type": "dataset"}, DATASET_TABS) is None
    assert key_for({"tab_type": None, "tab_id": "d1"}, DATASET_TABS) is None


def test_first_visit_returns_none_and_makes_the_key_active():
    store = TabContextStore[str]()

    assert store.switch(("dataset", "a"), "ignored: nothing is active yet") is None
    assert store.active_key == ("dataset", "a")
    assert len(store) == 0


def test_switch_saves_the_outgoing_context_and_returns_the_stored_one():
    store = TabContextStore[str]()
    store.switch(("dataset", "a"), None)
    assert store.switch(("dataset", "b"), "inputs of a") is None
    assert store.switch(("dataset", "a"), "inputs of b") == "inputs of a"

    assert store.get(("dataset", "b")) == "inputs of b"
    assert store.get(("dataset", "a")) == "inputs of a"


def test_switch_to_the_active_key_returns_the_context_just_saved():
    store = TabContextStore[str]()
    store.switch(("dataset", "a"), None)

    assert store.switch(("dataset", "a"), "fresh inputs") == "fresh inputs"


def test_switch_to_an_unscoped_tab_saves_but_activates_nothing():
    store = TabContextStore[str]()
    store.switch(("dataset", "a"), None)

    assert store.switch(None, "inputs of a") is None
    assert store.active_key is None
    assert store.get(("dataset", "a")) == "inputs of a"


def test_a_none_context_does_not_overwrite_a_stored_one():
    store = TabContextStore[str]()
    store.switch(("dataset", "a"), None)
    store.switch(("dataset", "b"), "inputs of a")
    store.switch(("dataset", "a"), "inputs of b")

    store.switch(("dataset", "b"), None)

    assert store.get(("dataset", "a")) == "inputs of a"


def test_drop_tab_matches_on_the_id_alone_and_reports_a_closed_active_tab():
    store = TabContextStore[str]()
    store.switch(("dataset", "a"), None)
    store.switch(("dataset", "b"), "inputs of a")

    assert store.drop_tab("a") is False
    assert store.get(("dataset", "a")) is None
    assert store.active_key == ("dataset", "b")

    assert store.drop_tab("b") is True
    assert store.active_key is None


def test_dropping_the_active_tab_stops_its_inputs_from_being_saved_back():
    store = TabContextStore[str]()
    store.switch(("dataset", "a"), None)
    store.drop_tab("a")

    store.switch(("dataset", "b"), "inputs of the closed tab a")

    assert ("dataset", "a") not in store
    assert len(store) == 0


def test_clear_forgets_everything():
    store = TabContextStore[str]()
    store.switch(("dataset", "a"), None)
    store.switch(("dataset", "b"), "inputs of a")

    store.clear()

    assert len(store) == 0
    assert store.active_key is None
