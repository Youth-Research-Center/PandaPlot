"""Configuration Manager Service

Emits config.loaded / .updated / .saved / .reset on the shared EventBus; each
event's data includes the *current* config object under key 'config'.

Notes:
    * Migration is deferred to a later phase (a hook is reserved where version differs)
    * File operations are defensive; failures fall back to defaults & log warnings
"""
from __future__ import annotations

import logging
import shutil
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from pandaplot.models.events.event_bus import EventBus
from pandaplot.models.events.event_types import ConfigEvents
from pandaplot.models.state.config import ApplicationConfig
from pandaplot.services.config.config_validation import validate_config


class ConfigManager:
    """Manage application configuration persistence & lifecycle."""

    def __init__(self, event_bus: EventBus, config_path: Path | None = None, *, auto_save: bool = True, backup: bool = True) -> None:
        self._log = logging.getLogger(self.__class__.__name__)
        self._event_bus = event_bus
        self._auto_save = auto_save
        self._backup_enabled = backup

        if config_path is None:
            # Default user config directory (~/.pandaplot/config.json)
            config_dir = Path.home() / ".pandaplot"
            config_dir.mkdir(parents=True, exist_ok=True)
            config_path = config_dir / "config.json"
        else:
            # Ensure parent exists
            config_path.parent.mkdir(parents=True, exist_ok=True)
        self._config_path = config_path

        self._config: ApplicationConfig = ApplicationConfig.default()

    # ---------------------------------------------------------------------
    # Properties
    # ---------------------------------------------------------------------
    @property
    def config(self) -> ApplicationConfig:  # read-only exposure
        return self._config

    @property
    def path(self) -> Path:
        return self._config_path

    # ---------------------------------------------------------------------
    # Core operations
    # ---------------------------------------------------------------------
    def load(self) -> ApplicationConfig:
        """Load configuration from disk (or defaults if unavailable).

        Returns live ApplicationConfig instance referenced by manager. An
        unreadable or corrupt file is left in place and logged as a warning.
        Emits config.loaded event regardless of success (with 'source': 'file'|'default').
        """
        source = "default"
        if self._config_path.exists():
            try:
                raw = self._config_path.read_text(encoding="utf-8")
                loaded = ApplicationConfig.from_json(raw)
                # Hook for future migration when loaded.version != CONFIG_VERSION
                self._config = loaded
                source = "file"
            except Exception as exc:  # noqa: BLE001
                self._log.warning("Failed to load config; using defaults (%s)", exc)
                self._config = ApplicationConfig.default()
        else:
            self._config = ApplicationConfig.default()
        warnings = validate_config(self._config)
        self._event_bus.emit(
            ConfigEvents.CONFIG_LOADED,
            {"config": self._config, "source": source, "warnings": warnings},
        )
        return self._config

    def save(self) -> bool:
        """Persist current configuration to disk (JSON).

        Returns True on success, False if the write failed. Still catches
        and logs every exception rather than raising (same "defensive"
        philosophy as the rest of this class), but now lets callers that
        need to know -- e.g. ChangeSettingsCommand, which SettingsDialog's
        apply-if-changed guard relies on -- distinguish a real disk failure
        from a successful save.
        """
        try:
            if self._backup_enabled and self._config_path.exists():
                backup_path = self._config_path.with_suffix(self._config_path.suffix + ".bak")
                try:
                    shutil.copy2(self._config_path, backup_path)
                except Exception as exc:  # noqa: BLE001
                    self._log.warning("Failed to create backup of config: %s", exc)

            data = self._config.to_json(indent=2)
            self._config_path.write_text(data, encoding="utf-8")
            self._event_bus.emit(ConfigEvents.CONFIG_SAVED, {"config": self._config, "path": str(self._config_path)})
            return True
        except Exception as exc:  # noqa: BLE001
            self._log.error("Failed to save configuration: %s", exc)
            return False

    def update(self, mapping: Mapping[str, Any], *, save: bool | None = None) -> ApplicationConfig:
        """Merge mapping into config and emit update.

        Args:
            mapping: partial nested mapping matching ApplicationConfig sections
            save: override auto_save behaviour (True/False). If None uses manager default.
        """
        before = self._config.to_dict()
        self._config.update_from_mapping(mapping)
        warnings = validate_config(self._config)
        after = self._config.to_dict()

        changes = _diff_nested(before, after)
        self._event_bus.emit(
            ConfigEvents.CONFIG_UPDATED,
            {"config": self._config, "changes": changes, "warnings": warnings},
        )

        do_save = self._auto_save if save is None else save
        if do_save:
            self.save()
        return self._config

    def reset(self, *, save: bool | None = None) -> ApplicationConfig:
        """Reset configuration to defaults (in-place)."""
        self._config.reset_defaults()
        warnings = validate_config(self._config)
        self._event_bus.emit(ConfigEvents.CONFIG_RESET, {"config": self._config, "changes": {"*": "reset"}, "warnings": warnings})

        if (self._auto_save if save is None else save):
            self.save()
        return self._config

    # Convenience wrappers
    def get(self) -> ApplicationConfig:
        return self._config

    def as_dict(self) -> dict:
        return self._config.to_dict()


# -------------------------------------------------------------------------
# Utility: compute nested diff (very small; avoids external deps)
# -------------------------------------------------------------------------

def _diff_nested(before: dict, after: dict) -> dict:
    """Return a nested dict of changes {path: (old, new)}.

    For simplicity paths are represented with dot notation keys.
    """
    changes: dict[str, tuple[Any, Any]] = {}

    def walk(b: Any, a: Any, path: str = "") -> None:
        if isinstance(b, dict) and isinstance(a, dict):
            # union of keys
            for key in set(b.keys()) | set(a.keys()):
                nb = b.get(key)
                na = a.get(key)
                new_path = f"{path}.{key}" if path else str(key)
                walk(nb, na, new_path)
        else:
            if b != a:
                changes[path] = (b, a)

    walk(before, after)
    return changes


__all__ = ["ConfigManager"]
