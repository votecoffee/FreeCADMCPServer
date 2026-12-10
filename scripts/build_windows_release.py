"""Build a Windows installer from clean committed source and the locked wheel closure."""

import argparse
import hashlib
import io
import json
import shutil
import subprocess
import sys
import tarfile
import zipfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codex_freecad.runtime_builder import build_wheel, git, wheel_files  # noqa: E402


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True, help="Fresh retained build directory")
    parser.add_argument("--wheelhouse", type=Path, required=True)
    parser.add_argument("--compiler", type=Path, help="Windows .NET Framework C# compiler")
    args = parser.parse_args()
    root = Path(__file__).resolve().parents[1]
    if git(root, "status", "--porcelain").strip():
        raise ValueError("Commit all source changes before packaging")
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    payload = output / "payload"
    payload.mkdir()
    # Export tracked source only; exclude personal work, venvs, caches and Git internals.
    with tarfile.open(fileobj=io.BytesIO(git(root, "archive", "HEAD"))) as archive:
        archive.extractall(payload, filter="data")
    wheel_dir = output / "build"
    wheel_dir.mkdir()
    wheel, commit, variations = build_wheel(root, wheel_dir)
    wheelhouse = payload / "wheelhouse"
    wheelhouse.mkdir()
    lock = json.loads((payload / "src/codex_freecad/runtime-windows-py313.json").read_bytes())
    audits = []
    for item in lock["wheels"]:
        source = args.wheelhouse / item["file"]
        wheel_files(source, item["sha256"])
        shutil.copyfile(source, wheelhouse / source.name)
        audits.append({"file": source.name, "sha256": item["sha256"]})
    shutil.copyfile(wheel, wheelhouse / wheel.name)
    release = json.loads((payload / "src/codex_freecad/release.json").read_bytes())
    manifest = {
        "schema_version": 1,
        "source_commit": commit,
        "package_version": release["package_version"],
        "app_wheel": wheel.name,
        "app_sha256": digest(wheel),
        "dependency_wheels": audits,
        "canonical_newline_variations": variations,
    }
    (payload / "release-manifest.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    archive_path = output / "payload.zip"
    with zipfile.ZipFile(archive_path, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as archive:
        for path in sorted(payload.rglob("*")):
            if path.is_file():
                archive.write(path, path.relative_to(payload).as_posix())
    compiler = args.compiler or Path("C:/Windows/Microsoft.NET/Framework64/v4.0.30319/csc.exe")
    assembly = output / "ReleaseVersion.cs"
    assembly.write_text(
        "using System.Reflection;\n"
        f'[assembly: AssemblyVersion("{release["assembly_file_version"]}")]\n'
        f'[assembly: AssemblyFileVersion("{release["assembly_file_version"]}")]\n'
        '[assembly: AssemblyProduct("FreeCADMCPServer")]\n'
        '[assembly: AssemblyTitle("FreeCADMCPServer Windows installer")]\n',
        encoding="utf-8",
    )
    installer = output / "FreeCADMCPServer-windows-x64-setup.exe"
    subprocess.run(
        [
            str(compiler),
            "/nologo",
            "/target:winexe",
            "/platform:x64",
            "/optimize+",
            "/reference:System.Windows.Forms.dll",
            "/reference:System.Drawing.dll",
            "/reference:System.IO.Compression.dll",
            "/reference:System.IO.Compression.FileSystem.dll",
            f"/win32icon:{payload / 'assets/FreeCADMCPServer.ico'}",
            f"/resource:{archive_path},FreeCADMCPServer.Payload.zip",
            f"/out:{installer}",
            str(root / "packaging/windows/Installer.cs"),
            str(assembly),
        ],
        check=True,
    )
    artifacts = list(output.glob("*.exe"))
    shutil.copyfile(wheel, output / wheel.name)
    artifacts.append(output / wheel.name)
    (output / "SHA256SUMS.txt").write_text(
        "".join(f"{digest(path)}  {path.name}\n" for path in artifacts), encoding="ascii"
    )
    print(
        json.dumps(
            {
                "source_commit": commit,
                "payload": str(payload),
                "installers": [str(path) for path in artifacts],
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
