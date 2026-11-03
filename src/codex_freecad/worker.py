"""Executed as a script by FreeCADCmd, never by the host Python interpreter."""

import sys

sys.dont_write_bytecode = True

import json  # noqa: E402
import os  # noqa: E402
from pathlib import Path  # noqa: E402

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from codex_freecad.engine import Engine  # noqa: E402

PREFIX = "@@CODEX_FREECAD@@"


def emit(value):
    sys.stdout.write("\n" + PREFIX + json.dumps(value, ensure_ascii=True) + "\n")
    sys.stdout.flush()


def main():
    try:
        engine = Engine(os.environ["CODEX_FREECAD_WORKSPACE"])
    except Exception as exc:
        emit({"error": {"type": type(exc).__name__, "message": str(exc)}})
        return
    emit({"ready": True, "status": engine.status()})
    for line in sys.stdin:
        request = result = None
        try:
            request = json.loads(line)
            if request.get("method") == "shutdown":
                break
            result = engine.call(request["method"], request.get("params", {}))
            emit({"id": request["id"], "result": result})
        except Exception as exc:
            emit(
                {
                    "id": request.get("id") if isinstance(request, dict) else None,
                    "error": {"type": type(exc).__name__, "message": str(exc)},
                }
            )
        finally:
            request = result = line = None  # Release completed args/geometry replies while idle.


# FreeCADCmd imports a .py script with its stem as __name__.
main()
