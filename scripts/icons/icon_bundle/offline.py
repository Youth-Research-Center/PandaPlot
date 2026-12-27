"""Checking the committed files against the manifest without the upstream packages."""

import json
from pathlib import Path

from icon_bundle.bundle import BUNDLE_NAME, SCHEMA_VERSION, BundleData, dump_bundle, icon_origin, source_meta
from icon_bundle.manifest import Manifest, load_manifest
from icon_bundle.notices import render_notices
from icon_bundle.svg import sanitize_svg


def _icon_problems(data: BundleData, manifest: Manifest) -> list[str]:
    """Return how the bundled icons differ from the ones the manifest lists."""
    problems: list[str] = []
    missing = sorted(set(manifest.icons) - set(data["icons"]))
    if missing:
        problems.append(f"icons missing: {', '.join(missing)}")
    extra = sorted(set(data["icons"]) - set(manifest.icons))
    if extra:
        problems.append(f"icons not in the manifest: {', '.join(extra)}")
    for name, entry in sorted(data["icons"].items()):
        source, _ = icon_origin(manifest, name)
        if entry["source"] != source:
            problems.append(f"{name}: source is '{entry['source']}' instead of '{source}'")
        if set(entry["weights"]) != set(manifest.weights):
            problems.append(f"{name}: weights are {sorted(entry['weights'])} instead of {sorted(manifest.weights)}")
        for weight, svg in entry["weights"].items():
            try:
                normalised = sanitize_svg(svg.encode("utf-8"), label=f"{name}/{weight}")
            except ValueError as error:
                problems.append(str(error))
            else:
                if normalised != svg:
                    problems.append(f"{name}/{weight} is not normalised")
    return problems


def offline_problems(manifest_path: Path, *, icons_dir: Path, notices_path: Path) -> list[str]:
    """Compare the committed bundle, licence files and notices with the manifest and with each other.

    It needs neither the network nor the download cache, so it cannot tell whether an SVG or a licence text still equals the
    upstream file, or whether an override now names another upstream icon; the full check does.

    Args:
        manifest_path: Path to ``icon_manifest.toml``.
        icons_dir: Directory with the bundle and the ``licenses`` directory.
        notices_path: Path to ``THIRD_PARTY_NOTICES.md``.

    Returns:
        One message per problem; empty when the files are consistent.

    Raises:
        ValueError: If the manifest is invalid or the bundle is not JSON.
        OSError: If the manifest or the bundle cannot be read.
    """
    manifest = load_manifest(manifest_path)
    bundle_path = icons_dir / BUNDLE_NAME
    bundle_text = bundle_path.read_text(encoding="utf-8")
    data: BundleData = json.loads(bundle_text)
    if data.get("schema_version") != SCHEMA_VERSION:
        return [f"{bundle_path}: schema_version is {data.get('schema_version')} instead of {SCHEMA_VERSION}"]

    problems = [f"{bundle_path}: {problem}" for problem in _icon_problems(data, manifest)]
    used = {icon_origin(manifest, icon)[0] for icon in manifest.icons}
    if data["sources"] != {name: source_meta(manifest.sources[name]) for name in used}:
        problems.append(f"{bundle_path}: sources differ from the ones pinned in the manifest")
    if bundle_text != dump_bundle(data):
        problems.append(f"{bundle_path}: not formatted as the script writes it")

    licenses_dir = icons_dir / "licenses"
    license_paths = {name: licenses_dir / f"{name}-LICENSE.txt" for name in data["sources"]}
    absent = [path for path in license_paths.values() if not path.is_file()]
    problems += [f"{path}: missing" for path in absent]
    problems += [f"{path}: its source is not used" for path in sorted(set(licenses_dir.glob("*-LICENSE.txt")) - set(license_paths.values()))]
    if not absent:
        notices = render_notices(data, {name: path.read_text(encoding="utf-8") for name, path in license_paths.items()})
        if not notices_path.is_file() or notices_path.read_text(encoding="utf-8") != notices:
            problems.append(f"{notices_path}: differs from the notices generated from the bundle")
    return problems
