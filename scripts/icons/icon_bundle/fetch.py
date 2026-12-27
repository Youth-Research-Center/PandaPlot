"""Downloading, verifying, caching and reading the pinned upstream npm tarballs."""

import base64
import hashlib
import io
import sys
import tarfile
import urllib.request
from contextlib import AbstractContextManager
from pathlib import Path
from typing import IO, Protocol

from icon_bundle.manifest import Source

# Strongest first. The sha1 hashes of old npm packages are not accepted.
_INTEGRITY_ALGORITHMS = ("sha512", "sha384", "sha256")


class Opener(Protocol):
    """The part of ``urllib.request.urlopen`` the download uses."""

    def __call__(self, url: str, /, *, timeout: float) -> AbstractContextManager[IO[bytes]]:
        """Open ``url`` for reading."""
        ...


def tarball_url(source: Source) -> str:
    """Return the npm registry URL of the source's pinned tarball."""
    basename = source.package.rsplit("/", 1)[-1]
    return f"https://registry.npmjs.org/{source.package}/-/{basename}-{source.version}.tgz"


def verify_integrity(data: bytes, integrity: str, *, label: str) -> None:
    """Check ``data`` against an npm integrity string.

    The string holds one or more ``<algorithm>-<base64>`` hashes separated by spaces. As in Subresource Integrity, only the
    hashes of the strongest supported algorithm count, and one of them has to match: a weaker hash never replaces a stronger one.

    Args:
        data: The downloaded bytes.
        integrity: The pinned integrity string.
        label: Names the package in error messages.

    Raises:
        ValueError: If no hash uses a supported algorithm or ``data`` does not match.
    """
    hashes: dict[str, list[str]] = {}
    for token in integrity.split():
        algorithm, separator, digest = token.partition("?")[0].partition("-")
        if separator:
            hashes.setdefault(algorithm, []).append(digest)
    strongest = next((algorithm for algorithm in _INTEGRITY_ALGORITHMS if algorithm in hashes), None)
    if strongest is None:
        raise ValueError(f"No supported integrity hash for {label} in '{integrity}': expected {', '.join(_INTEGRITY_ALGORITHMS)}")
    actual = base64.b64encode(hashlib.new(strongest, data).digest()).decode("ascii")
    if actual not in hashes[strongest]:
        raise ValueError(f"Integrity mismatch for {label}: expected {strongest} {' or '.join(hashes[strongest])}, got {actual}")


def fetch_tarball(source: Source, cache_dir: Path, *, opener: Opener = urllib.request.urlopen) -> bytes:
    """Return the source's tarball bytes, from the verified local cache or the npm registry.

    Args:
        source: The pinned package.
        cache_dir: Directory that caches verified tarballs.
        opener: Callable with the ``urllib.request.urlopen(url, timeout=...)`` shape (injectable for tests).

    Returns:
        The verified tarball bytes.

    Raises:
        OSError: If the download fails.
        ValueError: If the downloaded bytes do not match the pinned integrity. Nothing is cached in that case.
    """
    label = f"{source.package}@{source.version}"
    cache_path = cache_dir / f"{source.package.replace('/', '__')}-{source.version}.tgz"
    if cache_path.is_file():
        cached = cache_path.read_bytes()
        try:
            verify_integrity(cached, source.integrity, label=label)
        except ValueError as error:
            print(f"Ignoring corrupt cache entry {cache_path}: {error}", file=sys.stderr)
        else:
            return cached
    with opener(tarball_url(source), timeout=60) as response:
        data = response.read()
    verify_integrity(data, source.integrity, label=label)
    cache_dir.mkdir(parents=True, exist_ok=True)
    cache_path.write_bytes(data)
    return data


def read_package_files(tarball: bytes, wanted: set[str]) -> dict[str, bytes]:
    """Read the wanted ``package/<path>`` files from an npm tarball in memory (nothing is extracted to disk).

    Args:
        tarball: The gzipped tarball.
        wanted: Paths relative to the package root.

    Returns:
        The content of every wanted file the tarball has; the others are left out.
    """
    found: dict[str, bytes] = {}
    with tarfile.open(fileobj=io.BytesIO(tarball), mode="r:gz") as archive:
        for member in archive:
            relative = member.name.removeprefix("package/")
            if relative in wanted and member.isfile():
                handle = archive.extractfile(member)
                if handle is not None:
                    found[relative] = handle.read()
    return found
