#!/usr/bin/env python3
"""Package the Windows app folder as a setup wizard (Inno Setup) and a Microsoft Store package (MSIX).

Build the app folder first with ``scripts/build_installer.py --standalone``.
"""

import argparse
import os
import re
import shutil
import subprocess
import sys
from dataclasses import dataclass
from pathlib import Path
from string import Template
from xml.sax.saxutils import escape

from PIL import Image

REPO_ROOT = Path(__file__).resolve().parent.parent
PACKAGING_DIR = REPO_ROOT / "packaging" / "windows"
APP_ICON = REPO_ROOT / "pandaplot" / "gui" / "resources" / "icons" / "app_icon.png"
# Nuitka names the executable after the entry point (pandaplot/app.py).
BUILT_EXE_NAME = "app.exe"
APP_EXE_NAME = "PandaPlot.exe"
MSIX_LOGO_SIZES = {"StoreLogo.png": 50, "Square44x44Logo.png": 44, "Square150x150Logo.png": 150}
# Environment variable of each base folder Inno Setup installs into, and the compiler's place below it.
_ISCC_LOCATIONS = {
    "ProgramFiles(x86)": "Inno Setup */ISCC.exe",
    "ProgramFiles": "Inno Setup */ISCC.exe",
    "LOCALAPPDATA": "Programs/Inno Setup */ISCC.exe",
}
_VERSION_PATTERN = re.compile(r"v?(\d+)\.(\d+)\.(\d+)(-[0-9A-Za-z.]+)?")


class PackagingError(Exception):
    """A packaging step cannot run; the message says what to fix."""


@dataclass(frozen=True)
class ReleaseVersion:
    """A release tag such as ``v1.2.0-rc1`` split into the forms Windows needs."""

    major: int
    minor: int
    patch: int
    suffix: str = ""

    @classmethod
    def parse(cls, tag: str) -> "ReleaseVersion":
        """Parse a release tag.

        Args:
            tag: ``1.2.3`` with an optional leading ``v`` and pre-release suffix.

        Returns:
            The parsed version.

        Raises:
            PackagingError: If the tag has another form or a number Windows cannot store.
        """
        match = _VERSION_PATTERN.fullmatch(tag)
        if match is None:
            raise PackagingError(f"Version '{tag}' must look like v1.2.3 or v1.2.3-rc1.")
        major, minor, patch = (int(part) for part in match.group(1, 2, 3))
        if max(major, minor, patch) > 65535:
            raise PackagingError(f"Version '{tag}' has a part above 65535, which Windows does not support.")
        return cls(major, minor, patch, match.group(4) or "")

    @property
    def display(self) -> str:
        return f"{self.major}.{self.minor}.{self.patch}{self.suffix}"

    @property
    def numeric(self) -> str:
        """Four-part version. The Store reserves the last part, which must be 0."""
        return f"{self.major}.{self.minor}.{self.patch}.0"


@dataclass(frozen=True)
class StoreIdentity:
    """Values Partner Center assigns to the app (Product management > Product identity)."""

    name: str
    publisher: str
    publisher_display_name: str


def prepare_app_dir(app_dir: Path) -> None:
    """Give the built executable its public name, so shortcuts and Task Manager show PandaPlot.

    Args:
        app_dir: The standalone build output.

    Raises:
        PackagingError: If the folder holds no built executable.
    """
    built_exe = app_dir / BUILT_EXE_NAME
    if built_exe.is_file():
        built_exe.replace(app_dir / APP_EXE_NAME)
    if not (app_dir / APP_EXE_NAME).is_file():
        raise PackagingError(f"No built app in {app_dir}. Run scripts/build_installer.py --standalone first.")


def find_iscc() -> Path:
    """Return the Inno Setup command-line compiler."""
    on_path = shutil.which("ISCC")
    if on_path:
        return Path(on_path)
    for variable, pattern in _ISCC_LOCATIONS.items():
        base = os.environ.get(variable)
        candidates = sorted(Path(base).glob(pattern)) if base else []
        if candidates:
            return candidates[-1]
    raise PackagingError("Inno Setup was not found. Install it from https://jrsoftware.org/isinfo.php.")


def find_makeappx() -> Path:
    """Return makeappx.exe from the newest installed Windows SDK."""
    on_path = shutil.which("makeappx")
    if on_path:
        return Path(on_path)
    kits = Path(os.environ.get("ProgramFiles(x86)", "")) / "Windows Kits" / "10" / "bin"
    candidates = list(kits.glob("10.*/x64/makeappx.exe"))
    if not candidates:
        raise PackagingError("makeappx.exe was not found. Install the Windows SDK.")
    return max(candidates, key=lambda path: tuple(int(part) for part in path.parent.parent.name.split(".")))


def build_setup(app_dir: Path, output_dir: Path, version: ReleaseVersion) -> Path:
    """Compile the setup wizard.

    Args:
        app_dir: Folder with PandaPlot.exe and its libraries.
        output_dir: Folder the setup program is written to.
        version: Version to stamp on the setup program.

    Returns:
        The path of the setup program.
    """
    command = [
        str(find_iscc()),
        "/Qp",
        f"/DAppVersion={version.display}",
        f"/DNumericVersion={version.numeric}",
        f"/DSourceDir={app_dir}",
        f"/DOutputDir={output_dir}",
        str(PACKAGING_DIR / "pandaplot.iss"),
    ]
    subprocess.run(command, check=True)
    return output_dir / f"PandaPlot-{version.display}-Setup.exe"


def render_manifest(version: ReleaseVersion, identity: StoreIdentity) -> str:
    """Fill in the MSIX manifest template.

    Args:
        version: Package version. The Store rejects a major version of 0.
        identity: Product identity from Partner Center.

    Returns:
        The manifest XML.

    Raises:
        PackagingError: If the Store cannot accept the version.
    """
    if version.major == 0:
        raise PackagingError(f"The Microsoft Store needs version 1.0.0 or newer, not {version.display}.")
    values = {
        "identity_name": identity.name,
        "publisher": identity.publisher,
        "publisher_display_name": identity.publisher_display_name,
        "version": version.numeric,
    }
    template = Template((PACKAGING_DIR / "AppxManifest.template.xml").read_text(encoding="utf-8"))
    return template.substitute({key: escape(value, {'"': "&quot;"}) for key, value in values.items()})


def write_logos(assets_dir: Path) -> None:
    """Scale the app icon to the sizes the MSIX manifest names."""
    assets_dir.mkdir(parents=True, exist_ok=True)
    with Image.open(APP_ICON) as icon:
        for file_name, size in MSIX_LOGO_SIZES.items():
            icon.resize((size, size), Image.Resampling.LANCZOS).save(assets_dir / file_name)


def build_msix(app_dir: Path, output_dir: Path, version: ReleaseVersion, identity: StoreIdentity) -> Path:
    """Build the unsigned MSIX package; the Store signs it after certification.

    Args:
        app_dir: Folder with PandaPlot.exe and its libraries. It is not modified.
        output_dir: Folder the package is written to.
        version: Package version.
        identity: Product identity from Partner Center.

    Returns:
        The path of the package.
    """
    manifest = render_manifest(version, identity)
    makeappx = find_makeappx()
    layout_dir = output_dir / "msix-layout"
    if layout_dir.exists():
        shutil.rmtree(layout_dir)
    shutil.copytree(app_dir, layout_dir)
    try:
        shutil.copy(REPO_ROOT / "LICENSE", layout_dir / "LICENSE.txt")
        shutil.copy(REPO_ROOT / "THIRD_PARTY_NOTICES.md", layout_dir)
        write_logos(layout_dir / "Assets")
        (layout_dir / "AppxManifest.xml").write_text(manifest, encoding="utf-8")
        package = output_dir / f"PandaPlot-{version.display}.msix"
        subprocess.run([str(makeappx), "pack", "/o", "/d", str(layout_dir), "/p", str(package)], check=True)
    finally:
        shutil.rmtree(layout_dir)
    return package


def main(argv: list[str] | None = None) -> int:
    """Command-line entry point."""
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("format", choices=["setup", "msix", "check-version"], help="Package to build, or only validate --version.")
    parser.add_argument("--version", required=True, help="Release tag, e.g. v1.2.0.")
    parser.add_argument("--app-dir", type=Path, default=REPO_ROOT / "deployment" / "PandaPlot.dist", help="Standalone build output.")
    parser.add_argument("--output-dir", type=Path, default=REPO_ROOT / "deployment" / "packages", help="Where to write the package.")
    parser.add_argument("--identity-name", help="msix: Package/Identity/Name from Partner Center.")
    parser.add_argument("--publisher", help="msix: Package/Identity/Publisher from Partner Center (CN=...).")
    parser.add_argument("--publisher-display-name", help="msix: PublisherDisplayName from Partner Center.")
    args = parser.parse_args(argv)

    try:
        version = ReleaseVersion.parse(args.version)
        if args.format == "check-version":
            return 0
        app_dir = args.app_dir.resolve()
        output_dir = args.output_dir.resolve()
        prepare_app_dir(app_dir)
        output_dir.mkdir(parents=True, exist_ok=True)
        if args.format == "setup":
            package = build_setup(app_dir, output_dir, version)
        else:
            if not (args.identity_name and args.publisher and args.publisher_display_name):
                raise PackagingError("msix needs --identity-name, --publisher and --publisher-display-name from Partner Center.")
            identity = StoreIdentity(args.identity_name, args.publisher, args.publisher_display_name)
            package = build_msix(app_dir, output_dir, version, identity)
    except PackagingError as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    except subprocess.CalledProcessError as error:
        print(f"Error: {Path(error.cmd[0]).name} failed with exit code {error.returncode}.", file=sys.stderr)
        return 1
    print(f"Created {package}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
