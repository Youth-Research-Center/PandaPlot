"""Disambiguated display labels for project items shown in name-only
selectors (dataset/chart combo boxes, pick-a-chart lists, ...).

Plain names disambiguate items almost everywhere, but two items of the same
type can share a name -- two datasets in different folders, or two
wizard-created charts both defaulted to "New Chart" (see
`CreateChartFromWizardCommand._default_chart_name`). This module resolves
that by suffixing a colliding name with the item's folder path, and a number
if that is not enough. It lives here rather than on Dataset/Chart themselves:
the models don't care that a UI selector needs a unique label, so that's a
presentation concern, not a model one.
"""
from collections import Counter
from collections.abc import Sequence
from itertools import count
from typing import TYPE_CHECKING

from pandaplot.models.project.items.chart import Chart
from pandaplot.models.project.items.dataset import Dataset
from pandaplot.models.project.items.item import Item

if TYPE_CHECKING:
    from pandaplot.models.project.project import Project


def disambiguated_display_options(items: Sequence[Item], project: "Project") -> list[tuple[str, str]]:
    """(id, display_name) for each of `items`, in the given order.

    Every display name is different. When a name collides, it is suffixed
    with the item's folder path; items that share a folder as well are
    numbered in the given order ("Data  (Runs) #1", "Data  (Runs) #2").
    Unambiguous names are left untouched.
    """
    name_counts = Counter(item.name for item in items)
    labels: list[str] = []
    for item in items:
        if name_counts[item.name] <= 1:
            labels.append(item.name)
            continue
        folder_path = project.get_folder_path(item.id)
        location = " / ".join(folder_path) if folder_path else "project root"
        labels.append(f"{item.name}  ({location})")

    label_counts = Counter(labels)
    used = set(labels)
    options: list[tuple[str, str]] = []
    for item, label in zip(items, labels, strict=True):
        if label_counts[label] > 1 and name_counts[item.name] > 1:
            numbered = (f"{label} #{number}" for number in count(1))
            label = next(candidate for candidate in numbered if candidate not in used)
            used.add(label)
        options.append((item.id, label))
    return options


def dataset_display_options(project: "Project") -> list[tuple[str, str]]:
    """(id, display_name) for every dataset in `project`, in `get_all_items()`
    order. See `disambiguated_display_options` for how collisions are resolved.
    """
    datasets = [item for item in project.get_all_items() if isinstance(item, Dataset)]
    return disambiguated_display_options(datasets, project)


def chart_display_options(project: "Project") -> list[tuple[str, str]]:
    """(id, display_name) for every chart in `project`, in `get_all_items()`
    order. See `disambiguated_display_options` for how collisions are resolved.
    """
    charts = [item for item in project.get_all_items() if isinstance(item, Chart)]
    return disambiguated_display_options(charts, project)
