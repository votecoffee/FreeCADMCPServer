# Windows downloads and release builds

The [latest release](https://github.com/votecoffee/FreeCADMCPServer/releases/latest) contains
`FreeCADMCPServer-windows-x64-setup.exe`, an unsigned Windows x64 bootstrap installer,
the Python application wheel and `SHA256SUMS.txt`.

## Install

Install **Python 3.13 x64 with the `py` launcher** and **FreeCAD 1.0 or newer** first.
The installer uses Windows' included .NET Framework and Windows PowerShell. FreeCAD and
Python are separate prerequisites; their installers are not embedded.

1. Download the EXE and compare its SHA-256 with the release's `SHA256SUMS.txt`.
2. Run it, choose a fresh release folder, and optionally enter `FreeCADCmd.exe`'s path.
3. Keep Codex registration checked if the Codex CLI is installed. Otherwise clear it to
   install the standalone MCP/Python runtime.
4. Select **Install**. Open **FreeCADMCPServer** from the Start menu to inspect the selected
   runtime, or use the [Usage examples](../README.md#usage) to connect an MCP client.

The installer embeds the committed source, application wheel and every dependency wheel
from `runtime-windows-py313.json`. It creates a Python virtual environment and verifies
wheel hashes, RECORD contents and application source before selecting the prepared
runtime. Installing does not launch FreeCAD. Source releases still support `Install.cmd`.

Release files default to `%LOCALAPPDATA%\Programs\FreeCADMCPServer`. The durable runtime,
selected profile, state and default model workspace remain under
`%USERPROFILE%\.local\share\FreeCADMCPServer`, or their previously configured locations.
Updates retain earlier runtimes and the existing native binding.
An explicit `FreeCADCmd.exe` path selects headless mode; leave it blank to retain an
existing live-bridge binding. The setup log is
`setup.log` in the chosen release folder. A failed setup retains its extracted files;
after correcting a prerequisite, retry with that folder's `Install.cmd`.

This bootstrap installer does not register a Windows Apps & Features uninstaller.
Removing an extracted release folder does not remove the installed runtime or models.
Preserve those files and their state when retiring an installation. The EXE is unsigned;
the published SHA-256 identifies the release artifact, not a verified Windows publisher.

## Build

Use a clean committed checkout with the normal development environment. Supply a
wheelhouse containing every exact wheel listed by `src/codex_freecad/runtime-windows-py313.json`.
This includes the pinned `universal-codex-tools` framework wheel; do not substitute a
different framework release. Build tools may download setuptools while building the
application wheel; the finished installer uses the embedded runtime wheelhouse offline.

```powershell
.venv/Scripts/python.exe scripts/build_windows_release.py --output .local/releases/new-build --wheelhouse C:/wheelhouse
```

The script checks the source against Git, audits every dependency wheel, exports tracked
files, writes `release-manifest.json`, embeds the payload ZIP as an EXE resource, and
compiles `packaging/windows/Installer.cs` with the existing .NET Framework C# compiler.
Use `--compiler` to select that compiler explicitly. It records the exact source commit,
app wheel hash, dependency hashes and EXE checksum in the retained output.

The EXE's extraction-only mode permits payload verification without opening its GUI,
registering a plugin, changing Start menu entries or preparing a runtime:

```powershell
Start-Process -FilePath .local/releases/new-build/FreeCADMCPServer-windows-x64-setup.exe -ArgumentList '--extract', 'C:/fresh-payload-folder' -WindowStyle Hidden -Wait
```

For an isolated runtime check, run the extracted `scripts/Setup.ps1` with an explicit
private `-InstallRoot`, fresh `-Workspace`, the payload `-Wheelhouse`, `-Integration none`
and `-NoStartMenuShortcut`. Do not select the user's normal installed profile during
package validation. Native geometry, GUI interaction and normal-route availability are
separate acceptance checks.

## Record the README demo

Run `Capture-Demo.cmd` yourself to open a fresh isolated FreeCAD window and record its
own application surface for 22 seconds. The recorder requires Pillow in Python 3.13:

```powershell
py -3.13 -m pip install Pillow
.\Capture-Demo.cmd
```

It runs the shared modeling engine through six real stages: blank, rounded corners,
drilled holes, washers and bolts, geometry validation with BOM, then native save and
STEP export. This is a direct Python pipeline using the same engine as MCP, not a
recording of a chat or a simulated UI. The model consists of nine checked solids.
Only the new window is closed at the end. Existing FreeCAD documents are not inputs.

`application.png`, `pipeline.gif`, the model, STEP, BOM, raw frames and local receipt
are written under ignored `.local/media-capture/<timestamp>`. Review the PNG, GIF
duration and receipt before copying the public images into `assets/media`. Retain
the finished GIF, screenshot, source commit and verification receipt before removing
regenerable raw frames. Do not publish raw logs or workstation paths.

The modeling steps can be checked without a GUI:

```powershell
py -3.13 scripts/capture_readme_demo.py --verify --output .local/validation/new-pipeline-check
```
