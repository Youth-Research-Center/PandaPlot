"""Configuration data model (Phase 1.1).

This module defines the data *model* for the application configuration.
The *manager* (load/save, event emission) will be added in Phase 1.2.

Design goals:
	* Explicit section dataclasses (clarity / validation)
	* JSON‑serialisable (primitive types only in ``to_dict`` output)
	* Forward compatible (``version`` field + tolerant parsing)
	* Safe defaults and graceful fallback for malformed input

Future phases (migration, project specific overrides, events) will build
upon the structures defined here.
"""

from __future__ import annotations

import copy
import json
import math
from collections.abc import Mapping
from dataclasses import asdict, dataclass, field
from enum import Enum
from typing import Any

CONFIG_VERSION = "1.1.0"  # Increment when structure changes (migration hook)

# Config files written before 1.1.0 stored ``editor.line_numbers = True``, the
# default back then, although no editor read the setting (#544). Loading one of
# those files drops the stored value so the current default applies.
_LINE_NUMBERS_APPLIED_SINCE = (1, 1, 0)


class Theme(str, Enum):
	"""Enumerated UI themes.

	Keeping as ``str`` subclass so values serialize directly.
	"""

	LIGHT = "light"
	DARK = "dark"
	SYSTEM = "system"  # Follow OS / desktop environment


class LengthUnit(str, Enum):
	"""Display unit for chart width/height fields in the UI.

	Internal storage of chart size (``width_cm``/``height_cm`` on chart
	config, ``default_width_cm``/``default_height_cm`` here) is always
	centimeters; this only controls how values are shown/edited.
	"""

	CM = "cm"
	MM = "mm"
	IN = "in"


@dataclass(slots=True)
class AutoSaveConfig:
	enabled: bool = True
	interval_seconds: int = 120  # Reasonable default (2 min)

	def validate(self) -> None:
		if self.interval_seconds <= 0:
			# Fallback to a sane minimum rather than raising hard errors upstream
			self.interval_seconds = 60


@dataclass(slots=True)
class AppearanceConfig:
	theme: Theme = Theme.SYSTEM
	accent_color: str = "#4A56C6"  # Handoff indigo default
	interface_font_size: int = 12
	editor_font_size: int = 12
	sidebar_position: str = "left"  # Which side the sidebar is docked on ("left"/"right")

	def validate(self) -> None:
		self.interface_font_size = max(self.interface_font_size, 8)
		self.editor_font_size = max(self.editor_font_size, 8)
		if self.sidebar_position not in ("left", "right"):
			self.sidebar_position = "left"


@dataclass(slots=True)
class EditorConfig:
	word_wrap: bool = True
	line_numbers: bool = False  # Off by default: notes are mostly prose
	tab_size: int = 4

	def validate(self) -> None:
		if self.tab_size <= 0:
			self.tab_size = 4
		self.tab_size = min(self.tab_size, 16)


@dataclass(slots=True)
class ProjectConfig:
	"""Placeholder for future per‑project overrides.

	Currently empty; defined now to ease integration when TASK-001 arrives.
	"""

	# Example future field (commented):
	# default_chart_type: str = "line"

	def validate(self) -> None:
		"""No validation rules yet."""
		return


# Shared bounds for chart size in centimeters. The single source of truth for
# the min/max a chart can be sized to, referenced by both this config's
# validation and the GUI's size controls (chart_canvas.py, chart_editor.py,
# settings_dialog.py) so they can't drift out of sync.
MIN_CHART_WIDTH_CM = 2
MAX_CHART_WIDTH_CM = 100
MIN_CHART_HEIGHT_CM = 2
MAX_CHART_HEIGHT_CM = 100


@dataclass(slots=True)
class ChartDisplayConfig:
	"""Configuration for global chart display defaults (rendering / preview)."""
	dpi: int = 100
	default_width_cm: float = 20.0
	default_height_cm: float = 15.0
	measurement_unit: LengthUnit = LengthUnit.CM

	def validate(self) -> None:
		if not isinstance(self.measurement_unit, LengthUnit):
			try:
				self.measurement_unit = LengthUnit(self.measurement_unit)  # by value
			except ValueError:
				try:
					self.measurement_unit = LengthUnit[str(self.measurement_unit).upper()]  # by name
				except (KeyError, AttributeError):
					self.measurement_unit = LengthUnit.CM
		self.dpi = max(self.dpi, 50)
		self.dpi = min(self.dpi, 600)
		self.default_width_cm = max(self.default_width_cm, MIN_CHART_WIDTH_CM)
		self.default_width_cm = min(self.default_width_cm, MAX_CHART_WIDTH_CM)
		self.default_height_cm = max(self.default_height_cm, MIN_CHART_HEIGHT_CM)
		self.default_height_cm = min(self.default_height_cm, MAX_CHART_HEIGHT_CM)


@dataclass(slots=True)
class ApplicationConfig:
	"""Top-level application configuration.

	Contains global (cross‑project) settings plus nested sections. The public
	API intentionally keeps only a small set of convenience methods; persistence
	semantics belong in the forthcoming manager service.
	"""

	version: str = CONFIG_VERSION
	max_undo_levels: int = 10
	auto_save: AutoSaveConfig = field(default_factory=AutoSaveConfig)
	appearance: AppearanceConfig = field(default_factory=AppearanceConfig)
	editor: EditorConfig = field(default_factory=EditorConfig)
	project: ProjectConfig = field(default_factory=ProjectConfig)
	chart_display: ChartDisplayConfig = field(default_factory=ChartDisplayConfig)
	recent_projects: list[str] = field(default_factory=list)

	# ----- session persistence ---------------------------------------------------
	# Remembers what was open so it can be restored on the next launch.
	last_project_path: str | None = None
	# One entry per tab pane (index 0 = primary/left, index 1 = secondary/right if
	# the tab area was split), each an ordered list of item ids.
	last_tab_panes: list[list[str]] = field(default_factory=list)
	last_active_tab_id: str | None = None
	# QSplitter.sizes() for the tab panes, best-effort (ignored if its length
	# doesn't match the restored pane count).
	last_splitter_sizes: list[int] = field(default_factory=list)

	# ----- construction helpers -------------------------------------------------
	@classmethod
	def default(cls) -> ApplicationConfig:
		return cls()

	# ----- serialization --------------------------------------------------------
	def to_dict(self) -> dict[str, Any]:
		"""Return a JSON‑safe dict.

		We avoid ``asdict`` for nested Enum normalisation.
		"""

		return {
			"version": self.version,
			"max_undo_levels": self.max_undo_levels,
			"auto_save": asdict(self.auto_save),
			"appearance": {
				**asdict(self.appearance),
				"theme": self.appearance.theme.value,
			},
			"editor": asdict(self.editor),
			"project": asdict(self.project),
			"chart_display": {
				**asdict(self.chart_display),
				"measurement_unit": self.chart_display.measurement_unit.value,
			},
			"recent_projects": list(self.recent_projects),
			"last_project_path": self.last_project_path,
			"last_tab_panes": [list(pane) for pane in self.last_tab_panes],
			"last_active_tab_id": self.last_active_tab_id,
			"last_splitter_sizes": list(self.last_splitter_sizes),
		}

	def to_json(self, *, indent: int | None = 2) -> str:
		return json.dumps(self.to_dict(), indent=indent, sort_keys=True)

	# ----- validation -----------------------------------------------------------
	def validate(self) -> None:
		if not isinstance(self.max_undo_levels, int) or isinstance(self.max_undo_levels, bool):
			self.max_undo_levels = 10
		self.max_undo_levels = max(1, min(1000, self.max_undo_levels))
		self.auto_save.validate()
		self.appearance.validate()
		self.editor.validate()
		self.project.validate()
		self.chart_display.validate()

	# ----- mutation / update ----------------------------------------------------
	def update_from_mapping(self, data: Mapping[str, Any]) -> None:
		"""Merge values from a mapping (partial updates allowed).

		Unknown sections / keys are ignored (forward compatibility & safety).
		Primitive coercion is best‑effort; invalid types revert to defaults.
		"""

		# Sections mapping: section_name -> (instance, dataclass type)
		sections: dict[str, Any] = {
			"auto_save": self.auto_save,
			"appearance": self.appearance,
			"editor": self.editor,
			"project": self.project,
			"chart_display": self.chart_display,
		}

		# Handle recent_projects specially (flat list of strings)
		if isinstance(data.get("recent_projects"), list):
			clean: list[str] = []
			for entry in data["recent_projects"]:
				if isinstance(entry, str) and entry:
					clean.append(entry)
			# De-duplicate preserving order
			seen: set[str] = set()
			unique: list[str] = []
			for p in clean:
				if p not in seen:
					seen.add(p)
					unique.append(p)
			self.recent_projects = unique[:50]  # Cap to avoid unbounded growth

		# Session persistence fields (flat, not nested sections)
		if "last_project_path" in data:
			value = data["last_project_path"]
			self.last_project_path = value if isinstance(value, str) and value else None

		if isinstance(data.get("last_tab_panes"), list):
			panes: list[list[str]] = []
			for pane in data["last_tab_panes"]:
				if isinstance(pane, list):
					panes.append([t for t in pane if isinstance(t, str) and t])
			self.last_tab_panes = panes
		elif isinstance(data.get("last_open_tabs"), list):
			# Migrate an older, pre-split-view config: a single flat tab list
			# becomes the sole (primary) pane instead of being silently dropped.
			old_tabs = [t for t in data["last_open_tabs"] if isinstance(t, str) and t]
			if old_tabs:
				self.last_tab_panes = [old_tabs]

		if "last_active_tab_id" in data:
			value = data["last_active_tab_id"]
			self.last_active_tab_id = value if isinstance(value, str) and value else None

		if isinstance(data.get("last_splitter_sizes"), list):
			sizes: list[int] = []
			for s in data["last_splitter_sizes"]:
				if isinstance(s, int) and not isinstance(s, bool):
					sizes.append(s)
			self.last_splitter_sizes = sizes

		for key, value in data.items():
			if key == "version":
				# We keep existing version if mismatch; manager handles migration.
				continue
			if key == "max_undo_levels":
				try:
					if isinstance(value, bool):
						continue
					self.max_undo_levels = int(value)
				except (TypeError, ValueError, OverflowError):  # OverflowError: int(float("inf"))
					continue
				continue
			section_obj = sections.get(key)
			if section_obj is None or not isinstance(value, Mapping):
				continue
			for skey, sval in value.items():
				if not hasattr(section_obj, skey):
					continue
				current = getattr(section_obj, skey)
				try:
					if isinstance(current, Enum):
						# Accept either enum name or value
						if isinstance(sval, str):
							enum_type = type(current)
							try:
								sval_enum = enum_type(sval)  # by value
							except ValueError:
								try:
									sval_enum = enum_type[sval.upper()]
								except Exception:  # noqa: BLE001, S112 -- best-effort config coercion; an invalid enum value is skipped so the field keeps its current/default value
									continue
							setattr(section_obj, skey, sval_enum)
						continue
					# Basic type coercion for int/bool/str
					if isinstance(current, bool):
						if isinstance(sval, bool):
							setattr(section_obj, skey, sval)
						elif isinstance(sval, str):
							lowered = sval.lower()
							if lowered in {"true", "1", "yes", "on"}:
								setattr(section_obj, skey, True)
							elif lowered in {"false", "0", "no", "off"}:
								setattr(section_obj, skey, False)
						continue
					if isinstance(current, float):
						# NaN/inf (json.loads accepts both) would slip through the
						# max()/min() clamps in validate(), so keep the default.
						if isinstance(sval, (int, float)):
							if math.isfinite(sval):
								setattr(section_obj, skey, float(sval))
						elif isinstance(sval, str):
							try:
								fval = float(sval)
							except ValueError:
								continue
							if math.isfinite(fval):
								setattr(section_obj, skey, fval)
						continue
					if isinstance(current, int):
						if isinstance(sval, float) and not math.isfinite(sval):
							continue
						if isinstance(sval, (int, float)) or isinstance(sval, str) and sval.isdigit():
							setattr(section_obj, skey, int(sval))
						continue
					if isinstance(current, str):
						if isinstance(sval, str):
							setattr(section_obj, skey, sval)
						continue
				except Exception:  # noqa: BLE001, S112 - defensive; skip invalid values so config loading tolerates a malformed field instead of failing entirely
					continue

		self.validate()

	# ----- factory / parsing ----------------------------------------------------
	@classmethod
	def from_mapping(cls, data: Mapping[str, Any]) -> ApplicationConfig:
		cfg = cls.default()
		if not isinstance(data, Mapping):
			return cfg
		# If version present but different we *still* parse, after migrating
		# values whose meaning changed since that version.
		cfg.update_from_mapping(_migrate_mapping(data))
		return cfg

	@classmethod
	def from_dict(cls, data: dict[str, Any]) -> ApplicationConfig:  # alias
		return cls.from_mapping(data)

	@classmethod
	def from_json(cls, raw: str) -> ApplicationConfig:
		try:
			data = json.loads(raw)
		except Exception:  # noqa: BLE001
			return cls.default()
		if not isinstance(data, dict):
			return cls.default()
		return cls.from_mapping(data)

	# ----- utility --------------------------------------------------------------
	def clone(self) -> ApplicationConfig:
		return copy.deepcopy(self)

	def reset_defaults(self) -> None:
		"""Reset all sections to their default values (in-place)."""
		fresh = self.__class__.default()
		self.version = fresh.version
		self.auto_save = fresh.auto_save
		self.appearance = fresh.appearance
		self.editor = fresh.editor
		self.project = fresh.project
		self.chart_display = fresh.chart_display
		self.max_undo_levels = fresh.max_undo_levels


def _parse_version(value: Any) -> tuple[int, ...] | None:
	"""Return a ``"1.2.3"`` version string as ``(1, 2, 3)``, or None if it is not one."""
	if not isinstance(value, str):
		return None
	try:
		return tuple(int(part) for part in value.split("."))
	except ValueError:
		return None


def _migrate_mapping(data: Mapping[str, Any]) -> Mapping[str, Any]:
	"""Return ``data`` (a saved config) with values from older config versions migrated.

	A mapping without a readable ``version`` is a partial update or hand-written, so
	it is returned unchanged. ``data`` itself is never modified.
	"""
	version = _parse_version(data.get("version"))
	if version is None or version >= _LINE_NUMBERS_APPLIED_SINCE:
		return data
	editor = data.get("editor")
	if not isinstance(editor, Mapping) or "line_numbers" not in editor:
		return data
	return {**data, "editor": {key: value for key, value in editor.items() if key != "line_numbers"}}


# Public export surface
__all__ = [
	"CONFIG_VERSION",
	"AppearanceConfig",
	"ApplicationConfig",
	"AutoSaveConfig",
	"EditorConfig",
	"LengthUnit",
	"ProjectConfig",
	"Theme",
]
