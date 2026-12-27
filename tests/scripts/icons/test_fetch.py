"""Tests for icon_bundle.fetch (download + cache)."""

import io

import pytest
from icon_bundle.fetch import fetch_tarball, tarball_url, verify_integrity

from tests.scripts.icons.conftest import PHOSPHOR_TAR, integrity_of, make_source


def test_tarball_url_handles_scoped_packages():
    assert tarball_url(make_source()) == "https://registry.npmjs.org/@phosphor-icons/core/-/core-2.1.1.tgz"


def test_fetch_tarball_downloads_verifies_and_caches(tmp_path):
    calls = []

    def opener(url, timeout):
        calls.append(url)
        return io.BytesIO(PHOSPHOR_TAR)

    source = make_source()

    first = fetch_tarball(source, tmp_path, opener=opener)
    second = fetch_tarball(source, tmp_path, opener=opener)

    assert first == second == PHOSPHOR_TAR
    assert len(calls) == 1


def test_fetch_tarball_rejects_tampered_download(tmp_path):
    source = make_source()

    with pytest.raises(ValueError, match="Integrity mismatch"):
        fetch_tarball(source, tmp_path, opener=lambda url, timeout: io.BytesIO(b"tampered"))

    assert list(tmp_path.iterdir()) == []


def test_fetch_tarball_refetches_when_cache_is_corrupt(tmp_path):
    source = make_source()
    fetch_tarball(source, tmp_path, opener=lambda url, timeout: io.BytesIO(PHOSPHOR_TAR))
    (next(tmp_path.iterdir())).write_bytes(b"corrupt")
    calls = []

    def opener(url, timeout):
        calls.append(url)
        return io.BytesIO(PHOSPHOR_TAR)

    assert fetch_tarball(source, tmp_path, opener=opener) == PHOSPHOR_TAR
    assert len(calls) == 1


def test_verify_integrity_accepts_the_strongest_of_several_hashes():
    verify_integrity(b"data", f"sha1-ignored {integrity_of(b'data')}", label="x")
    verify_integrity(b"data", f"{integrity_of(b'data')}?option {integrity_of(b'data', 'sha256')}", label="x")


def test_verify_integrity_accepts_any_hash_of_the_strongest_algorithm():
    verify_integrity(b"data", f"{integrity_of(b'other')} {integrity_of(b'data')}", label="x")


def test_verify_integrity_does_not_fall_back_to_a_weaker_hash():
    integrity = f"{integrity_of(b'data', 'sha256')} {integrity_of(b'other')}"

    with pytest.raises(ValueError, match="Integrity mismatch for x.*sha512"):
        verify_integrity(b"data", integrity, label="x")


@pytest.mark.parametrize("integrity", ["", "   ", "sha512", "sha1-abc", "md5-abc sha1-def"])
def test_verify_integrity_fails_without_a_supported_hash(integrity):
    with pytest.raises(ValueError, match="No supported integrity hash for x"):
        verify_integrity(b"data", integrity, label="x")


@pytest.mark.parametrize("integrity", ["sha512-", "sha512-not base64", "sha512-%%%"])
def test_verify_integrity_treats_a_malformed_hash_as_a_mismatch(integrity):
    with pytest.raises(ValueError, match="Integrity mismatch for x"):
        verify_integrity(b"data", integrity, label="x")
