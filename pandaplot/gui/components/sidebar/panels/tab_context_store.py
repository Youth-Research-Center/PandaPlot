"""Per-tab storage of a sidebar panel's input context (see #548).

A panel that is scoped to the active tab saves its inputs when the user
switches away and restores them when the user switches back. This module holds
only the bookkeeping and has no Qt dependency; `SidebarPanel` wires it to the
tab and project events.
"""

from collections.abc import Collection, Mapping
from typing import Any

TabKey = tuple[str, str]


class TabContextStore[ContextT]:
    """Contexts keyed by ``(tab_type, tab_id)``, plus the key that is active now.

    Attributes:
        active_key: The tab whose inputs the panel currently shows, or None when
            the active tab is not one the panel is scoped to.
    """

    def __init__(self) -> None:
        self._contexts: dict[TabKey, ContextT] = {}
        self.active_key: TabKey | None = None

    @staticmethod
    def key_for(event_data: Mapping[str, Any], tab_types: Collection[str]) -> TabKey | None:
        """Build the store key for a tab event payload.

        Args:
            event_data: A ``TAB_CHANGED`` or ``TAB_CLOSED`` payload.
            tab_types: The tab types the panel is scoped to.

        Returns:
            ``(tab_type, tab_id)``, or None if the tab type is not in ``tab_types`` or there is no tab id.
        """
        tab_type = event_data.get("tab_type")
        tab_id = event_data.get("tab_id")
        if isinstance(tab_type, str) and tab_type in tab_types and isinstance(tab_id, str) and tab_id:
            return (tab_type, tab_id)
        return None

    def switch(self, new_key: TabKey | None, current_context: ContextT | None) -> ContextT | None:
        """Save the outgoing tab's context and make ``new_key`` active.

        Args:
            new_key: The tab becoming active, or None for a tab the panel is not scoped to.
            current_context: The inputs shown for the tab that is active now. Ignored
                when no tab is active or when it is None.

        Returns:
            The context stored for ``new_key``, or None on its first visit. When
            ``new_key`` is already active, this is the context just saved.
        """
        if self.active_key is not None and current_context is not None:
            self._contexts[self.active_key] = current_context
        self.active_key = new_key
        return self._contexts.get(new_key) if new_key is not None else None

    def get(self, key: TabKey) -> ContextT | None:
        """Return the stored context for ``key``, or None."""
        return self._contexts.get(key)

    def drop_tab(self, tab_id: str) -> bool:
        """Forget every context of a closed tab.

        ``TAB_CLOSED`` may carry no tab type, so entries are matched on the id alone.
        If the closed tab was active, the active key is cleared so the next
        `switch` does not save the closed tab's inputs back.

        Args:
            tab_id: The id of the closed tab.

        Returns:
            True if the closed tab was the active one.
        """
        for key in [key for key in self._contexts if key[1] == tab_id]:
            del self._contexts[key]
        if self.active_key is not None and self.active_key[1] == tab_id:
            self.active_key = None
            return True
        return False

    def clear(self) -> None:
        """Forget all contexts and the active key."""
        self._contexts.clear()
        self.active_key = None

    def __len__(self) -> int:
        return len(self._contexts)

    def __contains__(self, key: object) -> bool:
        return key in self._contexts
