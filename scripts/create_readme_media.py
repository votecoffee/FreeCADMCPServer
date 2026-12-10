"""Compose a 22-second pipeline GIF from existing genuine FreeCAD viewport media."""

import argparse
import hashlib
import json
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont, ImageOps, ImageSequence

INPUTS = [
    "PlanetaryGearbox.png",
    "PlanetaryGearbox-Exploded.png",
    "PlanetaryGearbox-Motion.gif",
    "PlanetaryGearbox-Movable.png",
]
STAGES = ["BUILD", "EXPLODE", "DRIVE JOINTS", "EXPORT"]
CAPTIONS = [
    "Create a native parametric planetary gearbox",
    "Inspect the assembly and its component structure",
    "Drive actual revolute-joint poses through the shared engine",
    "Save editable FCStd geometry and export STEP",
]


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--input", type=Path, required=True)
    parser.add_argument("--output", type=Path, default=Path("assets/media"))
    parser.add_argument("--font", type=Path, required=True)
    parser.add_argument("--bold-font", type=Path, required=True)
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    fonts = {
        "title": ImageFont.truetype(str(args.bold_font), 25),
        "stage": ImageFont.truetype(str(args.bold_font), 16),
        "caption": ImageFont.truetype(str(args.font), 21),
        "note": ImageFont.truetype(str(args.font), 14),
    }

    def compose(picture, stage):
        canvas = Image.new("RGB", (960, 700), "white")
        draw = ImageDraw.Draw(canvas)
        draw.rectangle((0, 0, 960, 69), fill="#101e30")
        draw.text((28, 17), "FreeCADMCPServer", font=fonts["title"], fill="#f2f7fb")
        draw.text((622, 25), "NATIVE CAD PIPELINE", font=fonts["stage"], fill="#9bc7e7")
        view = ImageOps.contain(picture.convert("RGB"), (930, 510), Image.Resampling.LANCZOS)
        canvas.paste(view, ((960 - view.width) // 2, 76 + (510 - view.height) // 2))
        draw.line((28, 596, 932, 596), fill="#dce5ec", width=1)
        for index, name in enumerate(STAGES):
            x = 28 + 230 * index
            color = "#2464a0" if index == stage else "#7d8b98"
            draw.rectangle((x, 611, x + 211, 615), fill="#f4a340" if index == stage else "#e3eaf0")
            draw.text((x, 625), f"{index + 1:02d}  {name}", font=fonts["stage"], fill=color)
        draw.text((28, 656), CAPTIONS[stage], font=fonts["caption"], fill="#21394f")
        return canvas.convert("P", palette=Image.Palette.ADAPTIVE, colors=128)

    with Image.open(args.input / INPUTS[0]) as picture:
        frames = [compose(picture, 0)]
    durations = [3000]
    with Image.open(args.input / INPUTS[1]) as picture:
        frames.append(compose(picture, 1))
    durations.append(4000)
    # Retain every native joint pose and its original timing, replayed twice.
    motion, motion_durations = [], []
    with Image.open(args.input / INPUTS[2]) as animation:
        for frame in ImageSequence.Iterator(animation):
            motion.append(compose(frame, 2))
            motion_durations.append(frame.info.get("duration", 80))
    for _ in range(2):
        frames.extend(motion)
        durations.extend(motion_durations)
    with Image.open(args.input / INPUTS[3]) as picture:
        frames.append(compose(picture, 3))
    ending = 22000 - sum(durations)
    if ending < 1000:
        raise ValueError("Input motion is too long for this 22-second presentation")
    durations.append(ending)
    target = args.output / "pipeline.gif"
    frames[0].save(
        target,
        save_all=True,
        append_images=frames[1:],
        duration=durations,
        loop=0,
        disposal=2,
        optimize=False,
    )
    with Image.open(target) as animation:
        duration = sum(frame.info.get("duration", 0) for frame in ImageSequence.Iterator(animation))
    assert duration == 22000
    # FreeCAD PNG metadata can contain the source workstation's absolute path.
    # Preserve the actual RGB pixels while excluding all ancillary metadata.
    with Image.open(args.input / INPUTS[0]) as source:
        clean = Image.new("RGB", source.size)
        clean.paste(source.convert("RGB"))
        clean.save(args.output / "planetary-gearbox.png", optimize=True)
    manifest = {
        "format": "edited native viewport demonstration",
        "duration_ms": duration,
        "motion": "Every original native joint pose and frame duration, replayed twice",
        "timing": "Presentation pacing; not wall-clock modeling performance",
        "public_preview": "Original RGB pixels; ancillary PNG metadata removed",
        "source_examples": ["examples/planetary_gearbox.py", "examples/movable_planetary.py"],
        "input_sha256": {
            name: hashlib.sha256((args.input / name).read_bytes()).hexdigest() for name in INPUTS
        },
        "output_sha256": {
            path.name: hashlib.sha256(path.read_bytes()).hexdigest()
            for path in (target, args.output / "planetary-gearbox.png")
        },
    }
    (args.output / "provenance.json").write_text(
        json.dumps(manifest, indent=2) + "\n", encoding="utf-8"
    )
    print(json.dumps({"duration_ms": duration, "bytes": target.stat().st_size}))


if __name__ == "__main__":
    main()
