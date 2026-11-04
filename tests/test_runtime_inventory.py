"""Fresh closure validation keeps every check while avoiding duplicate metadata I/O."""

import ast
import hashlib
import json
import stat
from collections import Counter
from pathlib import Path
from types import SimpleNamespace

import pytest

from codex_freecad import __package_version__, offline_setup


@pytest.fixture
def closure(tmp_path):
    root = tmp_path / "runtime"
    root.mkdir()
    for name, version in {
        "codex_freecad": __package_version__,
        "mcp": "2.3.0",
        "universal_codex_tools": "26.1103.235526",
    }.items():
        folder = root / f"{name}-{version}.dist-info"
        folder.mkdir()
        (folder / "METADATA").write_text(f"Name: {name.replace('_', '-')}\nVersion: {version}\n")
    package = root / "codex_freecad"
    package.mkdir()
    for name in (
        "__init__.py",
        "release.json",
        "process_lifetime.py",
        "offline_session.py",
        "offline_interpreter.py",
        "offline.py",
    ):
        (package / name).write_bytes(Path(offline_setup.__file__).with_name(name).read_bytes())
    output = tmp_path / "candidate"
    offline_setup.generate(tmp_path, output, root)
    expected = json.loads((output / "closure.json").read_bytes())["files"]
    # Run the generated validation statements themselves without entering a
    # process/metadata lease or executing any application/native runtime module.
    tree = ast.parse((output / "offline-launch.py").read_text())
    loop = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.For)
        and isinstance(node.iter, ast.Call)
        and isinstance(node.iter.func, ast.Attribute)
        and node.iter.func.attr == "rglob"
    )
    comparison = next(
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.If)
        and isinstance(node.test, ast.Compare)
        and isinstance(node.test.left, ast.Name)
        and node.test.left.id == "actual"
    )
    code = compile(ast.Module(body=[loop, comparison], type_ignores=[]), "closure-fixture", "exec")

    def validate():
        env = dict(
            runtime=root,
            actual={},
            total=0,
            closure={"files": expected},
            hashlib=hashlib,
            stat=stat,
        )
        exec(code, env)
        return env["actual"]

    return root, expected, validate


@pytest.mark.parametrize("mode", ["preparation", "generated-entry"])
def test_each_file_uses_one_fresh_nonfollowing_stat(closure, monkeypatch, record_property, mode):
    root, expected, validate = closure
    files = {root / name for name in expected}
    calls, followed = Counter(), []
    original = Path.stat

    def observed(path, *args, **kwargs):
        if path in files:
            calls[str(path.relative_to(root))] += 1
            followed.append(kwargs.get("follow_symlinks", True))
        return original(path, *args, **kwargs)

    monkeypatch.setattr(Path, "stat", observed)
    actual = offline_setup.inventory(root) if mode == "preparation" else validate()
    assert actual == expected
    record_property("per_file_metadata_calls", dict(calls))
    assert set(calls.values()) == {1}
    assert not any(followed)


@pytest.mark.parametrize("mode", ["preparation", "generated-entry"])
@pytest.mark.parametrize("violation", ["symlink", "reparse", "byte-budget", "bytecode"])
def test_both_inventory_paths_keep_rejections(closure, monkeypatch, mode, violation):
    root, expected, validate = closure
    target = root / next(iter(expected))
    original = Path.stat
    if violation == "bytecode":
        (root / "unreviewed.pyc").write_bytes(b"never loaded")
    else:

        def observed(path, *args, **kwargs):
            value = original(path, *args, **kwargs)
            if path == target:
                return SimpleNamespace(
                    st_mode=stat.S_IFLNK if violation == "symlink" else value.st_mode,
                    st_file_attributes=0x400 if violation == "reparse" else 0,
                    st_size=257 * 1024**2 if violation == "byte-budget" else value.st_size,
                )
            return value

        monkeypatch.setattr(Path, "stat", observed)
    with pytest.raises((RuntimeError, ValueError)):
        offline_setup.inventory(root) if mode == "preparation" else validate()


@pytest.mark.parametrize("violation", ["changed-file", "extra-file"])
def test_generated_validation_rehashes_bytes_and_complete_file_set(closure, violation):
    root, expected, validate = closure
    target = root / (next(iter(expected)) if violation == "changed-file" else "extra.txt")
    target.write_bytes(b"unreviewed new bytes")
    with pytest.raises(RuntimeError, match="bytes/file set changed"):
        validate()
