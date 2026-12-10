# Application icon

The supplied application icon shows a red F and blue gear inside braces. Its source PNG images are in [`icons/`](icons/) at 16, 20, 24, 32, 48, 64, 128 and 256 pixels.

`FreeCADMCPServer.ico` packages all eight PNG images unchanged for Windows shortcuts. The Start menu shortcut installer uses this file; rerun setup to create or update the shortcut.

The original project logo is [`branding/logo.svg`](branding/logo.svg), with a transparent
512-pixel PNG alternative. Its connected cube represents native CAD geometry exposed to
tools. This project mark is distinct from the FreeCAD project's own logo. The supplied
Windows application icon remains the icon used by setup and Start menu shortcuts.

[`branding/social-preview.png`](branding/social-preview.png) is a 1200 × 630 GitHub social
preview. The editable SVG is alongside it. To regenerate the raster assets with Pillow:

```powershell
py -3.13 scripts/create_brand_assets.py --font C:/Windows/Fonts/segoeui.ttf --bold-font C:/Windows/Fonts/segoeuib.ttf
```

Upload the PNG under the repository's **Settings → General → Social preview**. GitHub's
public REST API does not provide a social-preview upload endpoint.
