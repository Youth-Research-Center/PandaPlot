"""Building the icon bundle data from the manifest and the upstream packages."""

import json
from collections.abc import Callable
from dataclasses import dataclass
from typing import TypedDict

from icon_bundle.fetch import read_package_files
from icon_bundle.layouts import DEFAULT_SOURCE, upstream_path
from icon_bundle.manifest import Manifest, Source
from icon_bundle.svg import sanitize_svg

# The application checks it too: keep ``SCHEMA_VERSION`` in ``pandaplot/gui/resources/icon_library.py`` equal.
SCHEMA_VERSION = 1
BUNDLE_NAME = "icon_bundle.json"


class SourceMeta(TypedDict):
    """What the bundle records about an icon library it uses."""

    package: str
    title: str
    version: str
    license: str


class IconEntry(TypedDict):
    """One bundled icon: the library it comes from and its SVG markup per weight."""

    source: str
    weights: dict[str, str]


class BundleData(TypedDict):
    """The content of ``icon_bundle.json``."""

    schema_version: int
    sources: dict[str, SourceMeta]
    icons: dict[str, IconEntry]


@dataclass
class Bundle:
    """Generated bundle content: the JSON-serialisable data and the licence text per used source."""

    data: BundleData
    licenses: dict[str, str]


def icon_origin(manifest: Manifest, icon: str) -> tuple[str, str]:
    """Return the source name and the upstream name an icon is taken from, honouring overrides."""
    return manifest.overrides.get(icon, (DEFAULT_SOURCE, icon))


def source_meta(source: Source) -> SourceMeta:
    """Return the metadata the bundle records for a source."""
    return {"package": source.package, "title": source.title, "version": source.version, "license": source.license}


def build_bundle(manifest: Manifest, fetch: Callable[[Source], bytes]) -> Bundle:
    """Build the bundle data and licence texts described by the manifest.

    Args:
        manifest: The parsed manifest.
        fetch: Returns the tarball bytes for a source.

    Returns:
        The bundle data and the licence text of every source an icon is taken from.

    Raises:
        ValueError: If a package has no licence file or an unusable SVG, or listing every icon file missing from the packages.
    """
    plan: dict[str, dict[str, dict[str, str]]] = {}  # source -> icon -> weight -> upstream path
    for icon in manifest.icons:
        source, upstream_name = icon_origin(manifest, icon)
        paths = {weight: upstream_path(source, upstream_name, weight) for weight in manifest.weights}
        plan.setdefault(source, {})[icon] = paths

    data: BundleData = {"schema_version": SCHEMA_VERSION, "sources": {}, "icons": {}}
    licenses: dict[str, str] = {}
    missing: list[str] = []
    for source_name, icons in sorted(plan.items()):
        source = manifest.sources[source_name]
        wanted = {path for paths in icons.values() for path in paths.values()} | {"LICENSE"}
        files = read_package_files(fetch(source), wanted)
        if "LICENSE" not in files:
            raise ValueError(f"{source.package} has no LICENSE file")
        licenses[source_name] = files["LICENSE"].decode("utf-8").replace("\r\n", "\n")
        data["sources"][source_name] = source_meta(source)
        for icon, paths in icons.items():
            weights: dict[str, str] = {}
            for weight, path in paths.items():
                if path not in files:
                    missing.append(f"{icon} ({source_name}: {path})")
                    continue
                weights[weight] = sanitize_svg(files[path], label=f"{source_name}:{path}")
            data["icons"][icon] = {"source": source_name, "weights": weights}
    if missing:
        raise ValueError("Icons missing from upstream packages: " + ", ".join(missing))
    return Bundle(data=data, licenses=licenses)


def dump_bundle(data: BundleData) -> str:
    """Serialise the bundle deterministically (sorted keys, one level of indentation)."""
    return json.dumps(data, indent=1, sort_keys=True, ensure_ascii=False) + "\n"
