"""Operator-run isolated FreeCAD demo capture; --verify uses FreeCADCmd only."""

import argparse
import hashlib
import json
import subprocess
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from codex_freecad.client import find_freecad_cmd  # noqa: E402


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--freecad-cmd")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--capture", action="store_true", help="Open and record an isolated window")
    mode.add_argument("--verify", action="store_true", help="Verify saved geometry without GUI")
    args = parser.parse_args()
    output = args.output.resolve()
    output.mkdir(parents=True, exist_ok=False)
    root = Path(__file__).resolve().parents[1]
    release_manifest = root / "release-manifest.json"
    if release_manifest.exists():
        commit = json.loads(release_manifest.read_bytes())["source_commit"]
    else:
        resolved = subprocess.run(
            ["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True
        )
        commit = resolved.stdout.strip() if resolved.returncode == 0 else None
    provenance = {
        "source_commit": commit,
        "source_sha256": {
            name: hashlib.sha256((root / name).read_bytes()).hexdigest()
            for name in ("examples/readme_pipeline.py", "src/codex_freecad/engine.py")
        },
        "mode": "capture" if args.capture else "verify",
    }
    (output / "source.json").write_text(json.dumps(provenance, indent=2) + "\n", encoding="utf-8")
    executable = Path(find_freecad_cmd(args.freecad_cmd))
    code = (
        "import sys, traceback\nfrom pathlib import Path\n"
        f"sys.path.insert(0, {str(root / 'src')!r})\n"
        f"sys.path.insert(0, {str(root / 'examples')!r})\n"
        "from readme_pipeline import capture, verify\n"
        "def run():\n"
        "    try:\n"
        f"        {'capture' if args.capture else 'verify'}({str(output)!r})\n"
        "    except Exception:\n"
        f"        Path({str(output / 'error.txt')!r}).write_text(traceback.format_exc())\n"
    )
    if args.capture:
        executable = executable.with_name("FreeCAD.exe")
        code += "from PySide import QtCore\nQtCore.QTimer.singleShot(2000, run)\n"
    else:
        code += "run()\n"
    script = output / ("capture.FCMacro" if args.capture else "verify.py")
    script.write_text(code, encoding="utf-8")
    print("Output: " + str(output), flush=True)
    with (output / "native.log").open("w", encoding="utf-8") as log:
        subprocess.run(
            [
                str(executable),
                "-u",
                str(output / "user.cfg"),
                "-s",
                str(output / "system.cfg"),
                str(script),
            ],
            cwd=output,
            stdout=log,
            stderr=log,
            check=True,
            timeout=180,
        )
    if (output / "error.txt").exists():
        raise RuntimeError((output / "error.txt").read_text())
    receipt = output / ("capture.json" if args.capture else "verified.json")
    if not receipt.exists():
        raise RuntimeError("FreeCAD did not finish; inspect " + str(output / "native.log"))
    if args.capture:
        from PIL import Image

        metadata = json.loads(receipt.read_text(encoding="utf-8"))
        frames, durations = [], []
        entries = metadata["frames"]
        for i, item in enumerate(entries):
            with Image.open(output / "frames" / item["file"]) as picture:
                picture.thumbnail((1000, 700), Image.Resampling.LANCZOS)
                frames.append(picture.convert("P", palette=Image.Palette.ADAPTIVE, colors=128))
            next_time = entries[i + 1]["seconds"] if i + 1 < len(entries) else 22.0
            durations.append(max(10, round((next_time - item["seconds"]) * 100) * 10))
        frames[0].save(
            output / "pipeline.gif",
            save_all=True,
            append_images=frames[1:],
            duration=durations,
            loop=0,
            optimize=False,
            disposal=2,
        )
        with Image.open(output / "pipeline.gif") as animation:
            from PIL import ImageSequence

            duration = sum(
                frame.info.get("duration", 0) for frame in ImageSequence.Iterator(animation)
            )
        if not 15000 <= duration <= 30000:
            raise RuntimeError(f"GIF duration is {duration / 1000:.2f}s; inspect capture timing")
        print(f"Verified GIF duration: {duration / 1000:.2f}s")
        print("Created application.png and pipeline.gif")
    print(receipt.read_text(encoding="utf-8") if args.verify else "Capture complete.")


if __name__ == "__main__":
    main()
