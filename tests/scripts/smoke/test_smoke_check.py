import subprocess
import sys
from pathlib import Path

import pytest
import smoke_check

from pandaplot.version import __version__


def test_a_package_outside_site_packages_is_rejected(tmp_path: Path) -> None:
    with pytest.raises(smoke_check.SmokeFailure, match="not from"):
        smoke_check.check_installed(smoke_check.package_directory(), tmp_path)


def test_another_version_is_rejected() -> None:
    with pytest.raises(smoke_check.SmokeFailure, match=r"expected '0\.0\.0'"):
        smoke_check.check_version("0.0.0")


def test_the_script_passes_against_the_development_install(tmp_path: Path) -> None:
    completed = subprocess.run(
        [sys.executable, "-I", smoke_check.__file__, __version__, "--skip-installed-check"],
        cwd=tmp_path, capture_output=True, text=True, timeout=100, check=False,
    )

    assert completed.returncode == 0, completed.stdout + completed.stderr
    assert "example projects load" in completed.stdout
