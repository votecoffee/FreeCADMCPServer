"""Reviewed wheel extraction refuses changed or escaping bytes before publication."""

import base64
import csv
import hashlib
import io
import json
import zipfile

import pytest

from codex_freecad import __package_version__
from codex_freecad.runtime_builder import build_wheel, extract_wheel, release_wheel, wheel_files


def wheel(tmp_path, *, member="fixture/code.py", wrong_record=False):
    path = tmp_path / "fixture.whl"
    data = b"# Harmless fixture, never imported\n"
    record = "fixture-1.dist-info/RECORD"
    rows = [
        [
            member,
            "sha256="
            + base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode(),
            str(len(data)),
        ],
        [record, "", ""],
    ]
    if wrong_record:
        rows[0][2] = "999"
    text = io.StringIO(newline="")
    csv.writer(text).writerows(rows)
    with zipfile.ZipFile(path, "w") as archive:
        archive.writestr(member, data)
        archive.writestr(record, text.getvalue())
    return path, hashlib.sha256(path.read_bytes()).hexdigest()


def test_exact_record_and_existing_runtime_bytes_are_preserved(tmp_path):
    path, expected = wheel(tmp_path)
    output = tmp_path / "runtime"
    extract_wheel(path, expected, output)
    assert (output / "fixture/code.py").read_bytes() == b"# Harmless fixture, never imported\n"
    (output / "fixture/code.py").write_bytes(b"existing different bytes")
    with pytest.raises(ValueError, match="Conflicting"):
        extract_wheel(path, expected, output)
    assert (output / "fixture/code.py").read_bytes() == b"existing different bytes"


@pytest.mark.parametrize(
    "member", ["../escape.py", "/absolute.py", "C:/drive.py", "folder\\backslash.py"]
)
def test_escaping_member_is_refused_before_extraction(tmp_path, member):
    path, expected = wheel(tmp_path, member=member)
    output = tmp_path / "runtime"
    with pytest.raises(ValueError, match="Unsafe|RECORD"):
        extract_wheel(path, expected, output)
    assert not output.exists()


def test_unreviewed_archive_and_bad_record_are_rejected(tmp_path):
    path, expected = wheel(tmp_path, wrong_record=True)
    with pytest.raises(ValueError, match="RECORD bytes"):
        wheel_files(path, expected)
    with pytest.raises(ValueError, match="reviewed SHA"):
        wheel_files(path, "0" * 64)


def release_fixture(tmp_path):
    package = tmp_path / "src/codex_freecad"
    package.mkdir(parents=True)
    (package / "fixture.py").write_bytes(b"# Released native source\n")
    files = {"codex_freecad/fixture.py": (package / "fixture.py").read_bytes()}
    record = f"codex_freecad-{__package_version__}.dist-info/RECORD"
    rows = []
    for name, data in files.items():
        encoded = base64.urlsafe_b64encode(hashlib.sha256(data).digest()).rstrip(b"=").decode()
        rows.append([name, "sha256=" + encoded, str(len(data))])
    rows.append([record, "", ""])
    text = io.StringIO(newline="")
    csv.writer(text).writerows(rows)
    files[record] = text.getvalue().encode()
    wheelhouse = tmp_path / "wheelhouse"
    wheelhouse.mkdir()
    path = wheelhouse / f"codex_freecad-{__package_version__}-py3-none-any.whl"
    with zipfile.ZipFile(path, "w") as archive:
        for name, data in files.items():
            archive.writestr(name, data)
    manifest = tmp_path / "release-manifest.json"
    receipt = {
        "schema_version": 1,
        "source_commit": "a" * 40,
        "package_version": __package_version__,
        "app_wheel": path.name,
        "app_sha256": hashlib.sha256(path.read_bytes()).hexdigest(),
    }
    manifest.write_text(json.dumps(receipt))
    return manifest, path, receipt


def test_prebuilt_release_does_not_require_git_or_build_tools(tmp_path):
    manifest, path, receipt = release_fixture(tmp_path)
    assert build_wheel(tmp_path, tmp_path / "unused") == (path, receipt["source_commit"], [])
    (tmp_path / "src/codex_freecad/fixture.py").write_bytes(b"# Changed source\n")
    with pytest.raises(ValueError, match="differs from shipped"):
        release_wheel(tmp_path, manifest)


@pytest.mark.parametrize(
    "field,value",
    [
        ("app_wheel", "../outside.whl"),
        ("source_commit", "not-a-commit"),
        ("package_version", "0.0.0"),
        ("app_sha256", "0" * 64),
    ],
)
def test_prebuilt_release_rejects_changed_manifest(tmp_path, field, value):
    manifest, _, receipt = release_fixture(tmp_path)
    receipt[field] = value
    manifest.write_text(json.dumps(receipt))
    with pytest.raises(ValueError):
        release_wheel(tmp_path, manifest)


def test_release_manifest_cannot_bypass_development_checkout_checks(tmp_path):
    release_fixture(tmp_path)
    (tmp_path / ".git").mkdir()
    with pytest.raises(ValueError, match="development checkout"):
        build_wheel(tmp_path, tmp_path / "unused")
