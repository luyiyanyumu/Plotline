"""The portable Rust ZIP must keep distribution-owned language servers and their dependencies."""

import zipfile

import pytest

from scripts.pack_rust_desktop import copy_zip_members, public_path, runtime_file


@pytest.mark.parametrize("name", [
    "runtimes/language-tools.json", "runtimes/language-build.json", "runtimes/java-tools.json",
    "runtimes/language-servers/markdown/marksman.exe", "runtimes/lombok/lombok.jar",
    "runtimes/java/bin/java.exe", "runtimes/jdtls/config_win/config.ini",
    "runtimes/language-servers/node/node_modules/bash-language-server/out/cli.js",
    "runtimes/node/node_modules/npm/bin/npm-cli.js",
])
def test_full_language_runtime_paths_are_selected(name):
    assert runtime_file(name)


def test_distribution_exception_does_not_admit_local_data():
    assert not public_path("web/node_modules/library/index.js")
    assert not runtime_file("runtimes/unrelated/node_modules/tool/bin.js")
    for name in ("runtimes/language-servers/node/node_modules/lib/.env",
                 "runtimes/language-servers/secret.key", "runtimes/language-servers/../.env",
                 "runtimes/language-servers/.git/config"):
        assert not runtime_file(name)


def test_raw_zip_transfer_excludes_unselected_records_and_keeps_readable_index(tmp_path):
    original, result = tmp_path / "original.zip", tmp_path / "edition.zip"
    entries = [("excluded-first", b"omitted marker"), ("one", b"x" * 3200),
               ("支持/二", b"r" * 25), ("excluded-middle", b"omitted marker"), ("last", b"z" * 200)]
    keep = {"one", "支持/二", "last"}
    with zipfile.ZipFile(original, "w") as archive:
        for name, data in entries:
            archive.writestr(name, data, compress_type=zipfile.ZIP_DEFLATED if name in keep else zipfile.ZIP_STORED)
    with zipfile.ZipFile(original) as archive, zipfile.ZipFile(result, "w") as target:
        copy_zip_members(archive, target, keep)
        target.writestr("new-engine", b"payload")
    with zipfile.ZipFile(result) as archive:
        assert set(archive.namelist()) == keep | {"new-engine"}
        assert archive.testzip() is None
        assert all(archive.read(name) == data for name, data in entries if name in keep)
    assert b"omitted marker" not in result.read_bytes()
