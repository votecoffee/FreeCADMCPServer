"""Render the project's original geometric logo and social card; requires Pillow."""

import argparse
import html
from pathlib import Path

from PIL import Image, ImageDraw, ImageFont

BLUE = "#3c94db"
ORANGE = "#f4a340"
INK = "#101e30"
FACES = [
    ([(64, 17), (105, 40), (64, 64), (23, 40)], "#76bee9"),
    ([(23, 40), (64, 64), (64, 110), (23, 87)], BLUE),
    ([(64, 64), (105, 40), (105, 87), (64, 110)], "#2464a0"),
]
LINKS = [(13, 20, 35, 33), (115, 20, 93, 33), (64, 122, 64, 100)]


def symbol_svg():
    polygons = "".join(
        f'<polygon points="{" ".join(f"{x},{y}" for x, y in points)}" fill="{color}"/>'
        for points, color in FACES
    )
    connections = "".join(
        f'<path d="M{x1} {y1} L{x2} {y2}" stroke="{ORANGE}" stroke-width="5"/>'
        f'<circle cx="{x1}" cy="{y1}" r="7" fill="{ORANGE}"/>'
        for x1, y1, x2, y2 in LINKS
    )
    return polygons + connections


def symbol(draw, x, y, size):
    scale = size / 128
    for points, color in FACES:
        draw.polygon([(x + a * scale, y + b * scale) for a, b in points], fill=color)
    for x1, y1, x2, y2 in LINKS:
        draw.line(
            (x + x1 * scale, y + y1 * scale, x + x2 * scale, y + y2 * scale),
            fill=ORANGE,
            width=max(1, round(5 * scale)),
        )
        r = 7 * scale
        draw.ellipse(
            (x + x1 * scale - r, y + y1 * scale - r, x + x1 * scale + r, y + y1 * scale + r),
            fill=ORANGE,
        )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--font", type=Path, required=True, help="Sans-serif TTF, e.g. Segoe UI")
    parser.add_argument("--bold-font", type=Path, required=True)
    args = parser.parse_args()
    output = Path(__file__).resolve().parents[1] / "assets/branding"
    output.mkdir(parents=True, exist_ok=True)
    (output / "logo.svg").write_text(
        '<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 128 128" role="img" '
        'aria-labelledby="title"><title id="title">FreeCADMCPServer connected CAD cube</title>'
        + symbol_svg()
        + "</svg>\n",
        encoding="utf-8",
    )
    logo = Image.new("RGBA", (1024, 1024))
    symbol(ImageDraw.Draw(logo), 0, 0, 1024)
    logo.resize((512, 512), Image.Resampling.LANCZOS).save(output / "logo.png")
    scale = 2
    card = Image.new("RGB", (1200 * scale, 630 * scale), INK)
    draw = ImageDraw.Draw(card)
    svg = [
        f'<svg xmlns="http://www.w3.org/2000/svg" width="1200" height="630" '
        f'viewBox="0 0 1200 630"><rect width="1200" height="630" fill="{INK}"/>'
    ]
    for x in range(24, 1200, 40):
        for y in range(24, 630, 40):
            draw.ellipse((x * scale, y * scale, (x + 1) * scale, (y + 1) * scale), fill="#20344c")
            svg.append(f'<circle cx="{x}" cy="{y}" r="0.7" fill="#20344c"/>')
    symbol(draw, 70 * scale, 65 * scale, 155 * scale)
    svg.append('<g transform="translate(70 65) scale(1.2109375)">' + symbol_svg() + "</g>")
    lines = [
        (255, 107, "FREECAD + MODEL CONTEXT PROTOCOL", 21, "#a9c6dd", False),
        (255, 145, "Native geometry. Connected tools.", 27, "#dbe8f3", False),
        (70, 275, "FreeCADMCPServer", 78, "#f3f7fb", True),
        (74, 385, "Create and edit CAD from your AI workflow.", 31, "#bdd0e1", False),
        (
            74,
            486,
            "Live editing  /  Headless automation  /  Reloadable tools",
            23,
            "#8fb1ce",
            False,
        ),
        (74, 558, "github.com/votecoffee/FreeCADMCPServer", 20, "#7897b3", False),
        (1045, 558, "MIT", 20, "#f4a340", True),
    ]
    for x, y, text, size, color, bold in lines:
        font = ImageFont.truetype(str(args.bold_font if bold else args.font), size * scale)
        draw.text((x * scale, y * scale), text, font=font, fill=color)
        svg.append(
            f'<text x="{x}" y="{y + size}" fill="{color}" font-size="{size}" '
            f'font-family="Segoe UI,Arial,sans-serif" font-weight="{700 if bold else 400}">'
            f"{html.escape(text)}</text>"
        )
    draw.line((74 * scale, 450 * scale, 1126 * scale, 450 * scale), fill="#2b435c", width=2)
    svg.append('<path d="M74 450H1126" stroke="#2b435c"/></svg>\n')
    card.resize((1200, 630), Image.Resampling.LANCZOS).save(
        output / "social-preview.png", optimize=True
    )
    (output / "social-preview.svg").write_text("".join(svg), encoding="utf-8")
    print(output)


if __name__ == "__main__":
    main()
